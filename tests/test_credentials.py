"""Юнит-тесты чистой логики проверки кредов (без FastAPI и БД)."""
from app.utils.verify_credentials import check_credentials


API = ("apiuser", "apipass")
BOT = ("botuser", "botpass")


def test_correct_pair_accepted():
    assert check_credentials("apiuser", "apipass", [API]) is True


def test_wrong_password_rejected():
    assert check_credentials("apiuser", "nope", [API]) is False


def test_bot_or_api_both_accepted():
    allowed = [BOT, API]
    assert check_credentials("botuser", "botpass", allowed) is True
    assert check_credentials("apiuser", "apipass", allowed) is True


def test_unknown_user_rejected():
    assert check_credentials("someone", "secret", [BOT, API]) is False


def test_empty_configured_pair_is_ignored():
    # Незаданный (пустой) логин бота не должен давать доступ по пустым кредам.
    assert check_credentials("", "", [("", ""), API]) is False
    assert check_credentials("", "", [("botuser", ""), API]) is False


def test_non_ascii_credentials_do_not_crash():
    # compare_digest кидает TypeError на не-ASCII — должно трактоваться как несовпадение, не падение.
    assert check_credentials("юзер", "парол", [API]) is False
