import secrets

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPBasic, HTTPBasicCredentials

from app.config import config


security = HTTPBasic()


def _matches(username: str, password: str, exp_user: str, exp_pass: str) -> bool:
    # compare_digest кидает TypeError на не-ASCII str — тогда это просто не совпадение (→ 401, не 500).
    try:
        return secrets.compare_digest(username, exp_user) and secrets.compare_digest(password, exp_pass)
    except TypeError:
        return False


def check_credentials(username: str, password: str, allowed: list[tuple[str, str]]) -> bool:
    """
    Проверяет пару логин/пароль против списка разрешённых пар (constant-time).

    Пары с пустым логином или паролем игнорируются — чтобы незаданный
    (пустой) логин бота не давал доступ по пустым кредам.
    Перебираются все пары без раннего выхода, чтобы время ответа не зависело
    от того, на какой паре совпало.
    """
    result = False
    for exp_user, exp_pass in allowed:
        if not exp_user or not exp_pass:
            continue
        if _matches(username, password, exp_user, exp_pass):
            result = True
    return result


def _unauthorized() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Incorrect username or password",
        headers={"WWW-Authenticate": "Basic"},
    )


def verify_credentials(credentials: HTTPBasicCredentials = Depends(security)) -> str:
    """Основной API-логин."""
    allowed = [(config.API_AUTH_USER, config.API_AUTH_PASSWORD)]
    if not check_credentials(credentials.username, credentials.password, allowed):
        raise _unauthorized()
    return credentials.username


def verify_bot_credentials(credentials: HTTPBasicCredentials = Depends(security)) -> str:
    """
    Логин для телеграм-бота. Принимает отдельные креды бота, а также основной
    API-логин (как суперсет), чтобы боту можно было выдать собственный пароль,
    не раздавая основной.
    """
    allowed = [
        (config.BOT_AUTH_USER, config.BOT_AUTH_PASSWORD),
        (config.API_AUTH_USER, config.API_AUTH_PASSWORD),
    ]
    if not check_credentials(credentials.username, credentials.password, allowed):
        raise _unauthorized()
    return credentials.username
