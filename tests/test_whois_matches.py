"""
Поведенческие тесты /whois по числу совпадений (на реальной БД).

Правило: 1..3 совпадения — отдаём всех; больше 3 — ничего не отдаём и просим
уточнить запрос (HTTP 400, detail="too_many_matches"); 0 — это 200 и пустой список.
Размер выдачи задаётся сервером; параметром его поднять нельзя.
"""
import psycopg2
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config import config
from app.routers.people import router as router_people


BOT_AUTH = ("botuser", "botpass")


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(router_people)
    return TestClient(app)


client = _client()


def _conn():
    pg = config.postgres
    return psycopg2.connect(host=pg.host, port=int(pg.port), user=pg.user, password=pg.password, dbname=pg.name)


def _seed(token: str, n: int, base_id: int):
    con = _conn()
    con.autocommit = True
    cur = con.cursor()
    cur.execute("DELETE FROM person WHERE nickname LIKE %s", (token + "%",))
    for i in range(n):
        cur.execute(
            "INSERT INTO person (id, name, nickname, nocode_int_id) "
            "VALUES (gen_random_uuid(), %s, %s, %s)",
            (f"Имя{i}", f"{token}{i}", base_id + i),
        )
    con.close()


def _cleanup(token: str):
    con = _conn()
    con.autocommit = True
    cur = con.cursor()
    cur.execute("DELETE FROM person WHERE nickname LIKE %s", (token + "%",))
    con.close()


@pytest.mark.parametrize(
    "n,base_id",
    [(1, 910000), (3, 920000)],
)
def test_whois_returns_all_when_within_limit(n, base_id):
    token = f"whoismatch{n}zz"
    _seed(token, n, base_id)
    try:
        r = client.get("/whois", params={"query": token}, auth=BOT_AUTH)
        assert r.status_code == 200
        body = r.json()
        assert len(body) == n
    finally:
        _cleanup(token)


def test_whois_zero_matches_is_empty_200():
    r = client.get("/whois", params={"query": "whoisn:nobodyzzz"}, auth=BOT_AUTH)
    assert r.status_code == 200
    assert r.json() == []


def test_whois_more_than_three_matches_is_too_many():
    token = "whoismatch4zz"
    _seed(token, 4, 930000)
    try:
        r = client.get("/whois", params={"query": token}, auth=BOT_AUTH)
        assert r.status_code == 400
        assert r.json() == {"detail": "too_many_matches"}
    finally:
        _cleanup(token)


def test_whois_caller_cannot_raise_limit_via_param():
    # даже с limit=100 в query-параметре 4 совпадения остаются «слишком много»
    token = "whoismatchparamzz"
    _seed(token, 4, 940000)
    try:
        r = client.get("/whois", params={"query": token, "limit": 100}, auth=BOT_AUTH)
        assert r.status_code == 400
        assert r.json() == {"detail": "too_many_matches"}
    finally:
        _cleanup(token)


def _seed_rows(rows: list[dict], base_id: int):
    con = _conn()
    con.autocommit = True
    cur = con.cursor()
    cur.execute("DELETE FROM person WHERE nocode_int_id BETWEEN %s AND %s", (base_id, base_id + 99))
    for i, row in enumerate(rows):
        cur.execute(
            "INSERT INTO person (id, name, first_name, nickname, nocode_int_id) "
            "VALUES (gen_random_uuid(), %s, %s, %s, %s)",
            (row.get("name", "N"), row.get("first_name"), row.get("nickname"), base_id + i),
        )
    con.close()


def _cleanup_range(base_id: int):
    con = _conn()
    con.autocommit = True
    cur = con.cursor()
    cur.execute("DELETE FROM person WHERE nocode_int_id BETWEEN %s AND %s", (base_id, base_id + 99))
    con.close()


def test_exact_match_wins_over_similar():
    # «Дым» при наличии «Дымок» и ещё похожих отдаёт только Дыма (точное совпадение),
    # а не too_many из-за похожих.
    base = 950000
    _seed_rows(
        [
            {"nickname": "Дым"},
            {"nickname": "Дымок"},
            {"nickname": "Дымочек"},
            {"nickname": "Дымка"},
            {"nickname": "Дымчик"},
        ],
        base,
    )
    try:
        r = client.get("/whois", params={"query": "Дым"}, auth=BOT_AUTH)
        assert r.status_code == 200
        body = r.json()
        assert len(body) == 1
        assert body[0]["nickname"] == "Дым"
    finally:
        _cleanup_range(base)


def test_common_name_is_fuzzy_and_too_many():
    # распространённое имя (поле first_name) ищется нестрого и даёт «слишком много»
    base = 960000
    _seed_rows([{"first_name": "Иван", "nickname": f"ivnname{i}"} for i in range(4)], base)
    try:
        r = client.get("/whois", params={"query": "Иван"}, auth=BOT_AUTH)
        assert r.status_code == 400
        assert r.json() == {"detail": "too_many_matches"}
    finally:
        _cleanup_range(base)


def test_short_callsign_found_exactly():
    # двухбуквенный позывной находится точным поиском, хотя он короче минимума для нестрогого
    base = 970000
    _seed_rows([{"nickname": "Дм"}], base)
    try:
        r = client.get("/whois", params={"query": "Дм"}, auth=BOT_AUTH)
        assert r.status_code == 200
        body = r.json()
        assert len(body) == 1
        assert body[0]["nickname"] == "Дм"
    finally:
        _cleanup_range(base)
