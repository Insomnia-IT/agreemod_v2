"""
Сборка ответа эндпоинта /whois.

Вынесено в отдельный модуль как чистая функция (без БД и без запроса),
чтобы приватную логику (что отдаём, а что нет) можно было покрыть тестами.
"""
from uuid import UUID

from app.config import config
from app.models.participation import Participation
from app.models.person import Person
from app.schemas.person import WhoisParticipation, WhoisResponseSchema


# Границы поиска /whois: чтобы одним логином нельзя было выкачать весь справочник
# и чтобы не отдавать «пакетную» выдачу.
WHOIS_MIN_QUERY_LEN = 3
# Если совпадений больше этого числа — ничего не отдаём и просим уточнить запрос
# (а не обрезаем молча). Размер выдачи задаётся сервером, вызывающий его не меняет.
WHOIS_MAX_MATCHES = 3


def is_searchable_term(term: str) -> bool:
    """Слишком короткий запрос не ищем (иначе 1-2 символа матчат пол-базы)."""
    return len(term) >= WHOIS_MIN_QUERY_LEN


def grist_record_url(row_id: int | None) -> str | None:
    """Ссылка на запись человека в Grist. row_id — это nocode_int_id (id строки)."""
    if row_id is None:
        return None
    template = config.grist.record_url_template
    if not template:
        return None
    return template.format(
        server=config.grist.server.rstrip("/"),
        doc_id=config.grist.doc_id,
        page=config.grist.record_page,
        section=config.grist.record_section,
        row_id=row_id,
    )


def _service_name(participation: Participation) -> str | None:
    direction = participation.direction
    if direction is None or isinstance(direction, (int, UUID)):
        return None
    return getattr(direction, "name", None)


def build_whois_response(person: Person, participations: list[Participation]) -> WhoisResponseSchema:
    """
    Собирает ответ /whois: позывной, имя, участия (год/служба/роль/статус), ссылка на Grist.

    Телефон, почту и фамилию НЕ включаем намеренно — их просто нет в схеме ответа.
    Удалённые участия отсеиваем.
    """
    items: list[WhoisParticipation] = []
    for part in participations:
        if getattr(part, "deleted", False):
            continue
        items.append(
            WhoisParticipation(
                year=part.year,
                direction=_service_name(part),
                role=str(part.role) if part.role else None,
                status=str(part.status) if getattr(part, "status", None) else None,
            )
        )
    items.sort(key=lambda i: i.year, reverse=True)
    return WhoisResponseSchema(
        nickname=person.nickname,
        # По решению Николая отдаём и общее поле name, и first_name.
        # Отдельное поле фамилии (last_name) НЕ отдаём.
        name=person.name,
        first_name=person.first_name,
        grist_url=grist_record_url(person.nocode_int_id),
        participations=items,
    )
