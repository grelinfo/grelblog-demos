"""Part 3: Why did my change disappear? Each test name ends with its rule id in SPEC.md."""

import asyncio
import importlib
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from types import ModuleType

import httpx
import pytest
from fastapi.testclient import TestClient

from conftest import STEPS, App, Database

PLAN = "/plans/2026-W45/meals"
FONDUE, RACLETTE, PIZZA = ({"recipe": r} for r in ("fondue", "raclette", "pizza"))
FIRST, FIX = "5_change_meal_first", "5_change_meal"


def add_fondue(app: App) -> str:
    """Add the meal as part 2 does. Returns its path."""
    return f"/meals/{httpx.post(f'{app.url}{PLAN}', json=FONDUE).json()['id']}"


def seen(app: App, meal: str) -> tuple[str, int]:
    """What a phone knows after it opens the week's plan: the recipe and its version."""
    plan = httpx.get(f"{app.url}{PLAN}").json()
    row = next(m for m in plan if meal.endswith(m["id"]))
    return row["recipe"], row["version"]


def if_match(version: int | None) -> dict[str, str]:
    return {} if version is None else {"If-Match": f'"{version}"'}


def change(app: App, meal: str, body: dict, version: int | None) -> httpx.Response:
    return httpx.put(f"{app.url}{meal}", json=body, headers=if_match(version))


def test_the_last_change_wins_P3_R01(run, db: Database) -> None:
    app = run(FIRST)
    meal = add_fondue(app)
    assert seen(app, meal)[0] == "fondue"  # what both phones show
    assert change(app, meal, RACLETTE, None).status_code == 200  # Alice
    assert change(app, meal, PIZZA, None).status_code == 200  # Bob, told that all is well
    assert seen(app, meal)[0] == "pizza"


def test_an_old_version_is_refused_P3_R02(run, db: Database) -> None:
    app = run(FIX)
    meal = add_fondue(app)
    assert seen(app, meal) == ("fondue", 1)
    alice = change(app, meal, RACLETTE, 1)
    assert (alice.status_code, alice.json()["version"]) == (200, 2)
    bob = change(app, meal, PIZZA, 1)
    assert bob.status_code == 412
    assert bob.json()["title"] == "Precondition failed"
    assert seen(app, meal) == ("raclette", 2)


def test_read_again_then_change_P3_R03(run, db: Database) -> None:
    app = run(FIX)
    meal = add_fondue(app)
    change(app, meal, RACLETTE, 1)
    assert change(app, meal, PIZZA, 1).status_code == 412
    recipe, version = seen(app, meal)
    assert recipe == "raclette"  # what the app shows Bob
    assert change(app, meal, PIZZA, version).status_code == 200
    assert seen(app, meal) == ("pizza", 3)


def test_ten_changes_at_once_keep_one_P3_R04(run, db: Database) -> None:
    apps = [run(FIX, GREL_ENVIRONMENT="production") for _ in range(2)]
    meal = add_fondue(apps[0])
    for version in range(1, 11):

        def send(n: int, version: int = version) -> int:
            return change(apps[n % 2], meal, {"recipe": f"meal {n}"}, version).status_code

        with ThreadPoolExecutor(max_workers=10) as pool:
            codes = list(pool.map(send, range(10)))
        assert sorted(codes) == [200] + [412] * 9
        assert seen(apps[1], meal) == (f"meal {codes.index(200)}", version + 1)


def test_a_change_without_a_version_is_refused_P3_R05(run, db: Database) -> None:
    app = run(FIX)
    meal = add_fondue(app)
    assert change(app, meal, PIZZA, None).status_code == 428
    assert seen(app, meal) == ("fondue", 1)


def test_a_retry_gets_the_first_answer_P3_R06(run, db: Database) -> None:
    app = run(FIX)
    meal = add_fondue(app)

    def tap(body: dict, version: int, key: str) -> httpx.Response:
        headers = {**if_match(version), "Idempotency-Key": key}
        return httpx.put(f"{app.url}{meal}", json=body, headers=headers)

    first = tap(RACLETTE, 1, "alice-1")  # the answer is lost
    again = tap(RACLETTE, 1, "alice-1")  # Alice's phone tries again
    assert first.status_code == again.status_code == 200
    assert again.json() == first.json()
    assert again.headers["idempotent-replayed"] == "true"
    assert tap(PIZZA, 1, "bob-1").status_code == 412  # a key does not hide an old version
    assert seen(app, meal) == ("raclette", 2)


@pytest.mark.parametrize("step", [FIRST, FIX])
def test_another_meal_is_not_blocked_P3_R07(run, db: Database, step: str) -> None:
    app = run(step)
    one, two = add_fondue(app), add_fondue(app)
    assert change(app, one, RACLETTE, 1).status_code == 200
    assert change(app, two, PIZZA, 1).status_code == 200


def test_a_deleted_meal_is_refused_P3_R08(run, db: Database) -> None:
    app = run(FIX)
    meal = add_fondue(app)
    db.run("DELETE FROM meals")
    assert change(app, meal, PIZZA, 1).status_code == 404


def test_a_version_without_quotes_is_refused_P3_R11(run, db: Database) -> None:
    app = run(FIX)
    meal = add_fondue(app)
    answer = httpx.put(f"{app.url}{meal}", json=PIZZA, headers={"If-Match": "1"})
    assert answer.status_code == 412
    assert seen(app, meal) == ("fondue", 1)


def test_the_answer_gives_the_next_version_P3_R12(run, db: Database) -> None:
    app = run(FIX)
    meal = add_fondue(app)
    version = change(app, meal, RACLETTE, 1).json()["version"]
    assert change(app, meal, PIZZA, 1).status_code == 412  # Alice again, with what she had
    assert change(app, meal, PIZZA, version).status_code == 200


def test_the_etag_header_is_not_the_version_P3_R14(run, db: Database) -> None:
    app = run(FIX)
    meal = add_fondue(app)
    put = change(app, meal, RACLETTE, 1)
    plan = httpx.get(f"{app.url}{PLAN}")
    for answer in (put, plan):  # grelmicro makes this ETag from the whole answer
        headers = {"If-Match": answer.headers["etag"]}
        assert httpx.put(f"{app.url}{meal}", json=PIZZA, headers=headers).status_code == 412
    assert change(app, meal, PIZZA, put.json()["version"]).status_code == 200


def test_adding_and_counting_need_no_version_P3_R13(run, db: Database) -> None:
    app = run(FIX)
    with ThreadPoolExecutor(max_workers=10) as pool:
        meals = list(pool.map(lambda _: add_fondue(app), range(10)))
    assert len(set(meals)) == len(db.rows("SELECT * FROM meals")) == 10  # both people's meals stay
    db.run("CREATE TABLE likes (likes int NOT NULL)")
    db.run("INSERT INTO likes VALUES (0)")
    with ThreadPoolExecutor(max_workers=10) as pool:
        list(pool.map(lambda _: db.run("UPDATE likes SET likes = likes + 1"), range(50)))
    assert db.rows("SELECT likes FROM likes") == [{"likes": 50}]


@pytest.fixture
def step(postgres_url: str, db: Database, monkeypatch) -> ModuleType:
    """The fixed step in this process, so a test can change one part of it."""
    monkeypatch.setenv("POSTGRES_URL", postgres_url)
    monkeypatch.syspath_prepend(str(STEPS))
    sys.modules.pop(FIX, None)
    return importlib.import_module(FIX)


def test_older_apps_can_be_let_through_P3_R09(step: ModuleType, monkeypatch) -> None:
    check = step.check_precondition
    monkeypatch.setattr(step, "check_precondition", lambda v: check(v, require=False))
    with TestClient(step.app) as client:
        meal = f"/meals/{client.post(PLAN, json=FONDUE).json()['id']}"
        assert client.put(meal, json=RACLETTE).status_code == 200  # no version
        # A version is still checked.
        assert client.put(meal, json=PIZZA, headers=if_match(1)).status_code == 412


def test_without_the_lock_a_change_is_lost_P3_R10(step: ModuleType, monkeypatch) -> None:
    both_read = threading.Barrier(2, timeout=10)

    async def read_without_lock(conn, meal_id) -> int:
        version = await conn.fetchval("SELECT version FROM meals WHERE id = $1", meal_id)
        await asyncio.to_thread(both_read.wait)
        return version

    monkeypatch.setattr(step, "lock_version", read_without_lock)
    with TestClient(step.app) as client:
        meal = f"/meals/{client.post(PLAN, json=FONDUE).json()['id']}"

        def send(body: dict) -> int:
            return client.put(meal, json=body, headers=if_match(1)).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            assert list(pool.map(send, [RACLETTE, PIZZA])) == [200, 200]  # one is gone
