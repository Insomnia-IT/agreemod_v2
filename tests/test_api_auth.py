"""
Тесты авторизации эндпоинтов и /whois через реальный FastAPI (TestClient).
Для авторизованных запросов используется реальная (пустая, мигрированная) БД.
"""
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.routers.feeder import router_feeder
from app.routers.people import router as router_people
from app.routers.photo_sync import router as router_photo_sync
from app.routers.sync_state import router as router_sync_state


API_AUTH = ("apiuser", "apipass")
BOT_AUTH = ("botuser", "botpass")
BAD_AUTH = ("hacker", "hacker")


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(router_feeder)
    app.include_router(router_people)
    app.include_router(router_sync_state)
    app.include_router(router_photo_sync)
    return TestClient(app)


client = _client()


# ---- feeder ----

def test_feeder_sync_auth():
    r = client.get("/feeder/sync", params={"from_date": "2024-07-01T12:00:00Z"})
    assert r.status_code == 401


def test_feeder_sync_valid_auth():
    r = client.get("/feeder/sync", params={"from_date": "2024-07-01T12:00:00Z"}, auth=API_AUTH)
    assert r.status_code != 401  # авторизация пройдена


# ---- sync-state ----

def test_sync_state_get_auth():
    r = client.get("/sync-state")
    assert r.status_code == 401


def test_sync_state_reset_auth():
    r = client.put("/sync-state/reset")
    assert r.status_code == 401


def test_sync_state_table_reset_auth():
    r = client.put("/sync-state/person/reset")
    assert r.status_code == 401


def test_sync_state_bad_credentials_rejected():
    r = client.get("/sync-state", auth=BAD_AUTH)
    assert r.status_code == 401


# ---- /whois ----

def test_whois_auth():
    r = client.get("/whois", params={"query": "иван"})
    assert r.status_code == 401


def test_whois_allows_bot_login():
    r = client.get("/whois", params={"query": "нет-такого-человека-zzz"}, auth=BOT_AUTH)
    assert r.status_code == 200
    assert r.json() == []


def test_whois_allows_api_login():
    r = client.get("/whois", params={"query": "нет-такого-человека-zzz"}, auth=API_AUTH)
    assert r.status_code == 200


def test_whois_rejects_bad_login():
    r = client.get("/whois", params={"query": "иван"}, auth=BAD_AUTH)
    assert r.status_code == 401


# ---- photo-sync ----

def test_photo_sync_all_auth():
    r = client.post("/photo-sync")
    assert r.status_code == 401


def test_photo_sync_one_auth():
    r = client.post("/photo-sync/1")
    assert r.status_code == 401


def test_photo_sync_bad_credentials_rejected():
    r = client.post("/photo-sync", auth=BAD_AUTH)
    assert r.status_code == 401
