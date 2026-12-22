import logging

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException

from app.config import config
from app.db.repos.participation import ParticipationRepo
from app.db.repos.person import PersonRepo
from app.dependencies.db import get_sqla_repo
from app.documenters import Q
from app.models.participation import Participation
from app.models.person import Person
from app.schemas.person import ParticipationShort, PersonFiltersDTO, PersonResponseSchema, TelebotResponseSchema, WhoisResponseSchema
from app.utils.verify_credentials import verify_bot_credentials, verify_credentials
from app.utils.whois import WHOIS_MAX_MATCHES, build_whois_response, is_searchable_term


router = APIRouter()
logger = logging.getLogger(__name__)


def _get_person_filters_dto(
    telegram: str | None = Q("Ник в Телеграм", None),
    phone_number: str | None = Q("Номер телефона", None),
    email: str | None = Q("Почта", None),
    strict: bool = False,
) -> PersonFiltersDTO:
    return PersonFiltersDTO(
        telegram=telegram,
        phone=phone_number,
        email=email,
        strict=strict,
    )


@router.get(
    "/persons",
    summary="Человеки",
    response_model=list[Person],
)
async def get_persons(
    username: Annotated[str, Depends(verify_credentials)],
    repo: PersonRepo = Depends(get_sqla_repo(PersonRepo)),
    page: int = Q("page", 1, description="page"),
    page_size: int = Q("page size", 10, description="page_size"),
):
    return await repo.retrieve_all(page=page, page_size=page_size)


@router.get(
    "/contacts",
    summary="Поиск в базе контактов оргов и волонтёров",
    response_model=list[PersonResponseSchema],
)
async def get_orgs_and_volunteers(
    username: Annotated[str, Depends(verify_credentials)],
    filters: PersonFiltersDTO = Depends(_get_person_filters_dto),
    order_by: str = Q("Поле сортировки", "nickname"),
    limit: int = Q("Количество записей на одной странице", 20),
    offset: int = Q("Смещение от начала", 0),
    repo: PersonRepo = Depends(get_sqla_repo(PersonRepo)),
):
    return await repo.retrieve_many(filters, order_by, limit, offset)


@router.get(
    "/contacts/search",
    summary="Человеки",
    response_model=TelebotResponseSchema | None,
)
async def get_telebot_person(
    username: Annotated[str, Depends(verify_credentials)],
    telegram: str,
    year: int | None = Q("Год участия", None),
    repo: PersonRepo = Depends(get_sqla_repo(PersonRepo)),
    repo_part: ParticipationRepo = Depends(get_sqla_repo(ParticipationRepo)),
):
    """
    API для работы с телеграм ботами по промокодам.

    Используется в:
    - https://github.com/Insomnia-IT/promocode_bot
    - https://git.asocialpsihopat.net/samson/promocode_bot_cw
    """
    clean = telegram.strip().lstrip("@").lower()
    person = await repo.retrieve(None, PersonFiltersDTO(telegram="@" + clean, strict=True))
    if not person:
        person = await repo.retrieve(None, PersonFiltersDTO(telegram=clean, strict=True))
    if not person:
        return None
    participations = await repo_part.retrieve_personal(person.nocode_int_id, True)

    if year:
        participations = [p for p in participations if p.year == year]

    roles = [i.role.lower() for i in participations if i.role]
    organiser = "организатор" in roles
    person_for_telebot = TelebotResponseSchema(
        uuid=person.id,
        nickname=person.nickname,
        lastname=person.last_name,
        name=person.name,
        telegram=person.telegram,
        email=person.email,
        second_email=person.email,
        phone_number=person.phone,
        role="организатор" if organiser else "волонтёр",
        volunteer=roles,
        organize=roles,
        participations=[
            ParticipationShort(
                year=p.year,
                direction_uuid=p.direction.id,
                role=str(p.role) if p.role else "",
            )
            for p in participations if p.direction
        ],
    )
    return person_for_telebot


@router.get(
    "/whois",
    summary="Единый поиск человека для телеграм-бота (без телефона, почты и фамилии)",
    response_model=list[WhoisResponseSchema],
)
async def whois(
    username: Annotated[str, Depends(verify_bot_credentials)],
    query: str = Q("Строка поиска", ..., description="Поиск сразу по всем полям: ник, позывной, прозвища, имя, фамилия, телефон, почта"),
    only_active: bool = Q(
        "Только действующее участие",
        False,
        description="TODO: критерий «действующего участия» не финализирован (см. ниже). Пока временная заглушка.",
    ),
    repo: PersonRepo = Depends(get_sqla_repo(PersonRepo)),
    repo_part: ParticipationRepo = Depends(get_sqla_repo(ParticipationRepo)),
):
    """
    Единый поиск человека для телеграм-бота.

    В ответе: позывной, имя, службы и роли по годам, ссылка на запись в Grist.
    Телефон, почта и фамилия намеренно НЕ отдаются.

    Размер выдачи ограничен сервером (WHOIS_MAX_MATCHES) и не меняется параметром.
    Если совпадений больше лимита — ничего не отдаём и просим уточнить запрос
    (HTTP 400, detail="too_many_matches"), чтобы не было «пакетной» выдачи.
    «Не найдено» — это 200 и пустой список.
    """
    term = query.strip()
    if not term:
        return []
    # Берём на одного больше лимита, чтобы отличить «ровно лимит» от «больше лимита».
    fetch = WHOIS_MAX_MATCHES + 1
    # Сначала точное совпадение (работает и для коротких позывных). Если точное есть —
    # отдаём его, к нестрогому поиску не переходим.
    persons = await repo.search_exact(term, limit=fetch)
    # Нестрогий поиск только если точного нет и запрос достаточно длинный.
    if not persons and is_searchable_term(term):
        persons = await repo.search_fuzzy(term, limit=fetch)
    if len(persons) > WHOIS_MAX_MATCHES:
        raise HTTPException(status_code=400, detail="too_many_matches")
    results: list[WhoisResponseSchema] = []
    for person in persons:
        participations = await repo_part.retrieve_personal(person.nocode_int_id, include_direction=True)
        # TODO(active-participation): финализировать критерий «действующего участия».
        #   Пока only_active=True — временная заглушка: фильтруем по текущему году события
        #   из настроек (config.CURRENT_EVENT_YEAR). Окончательный критерий (статус участия,
        #   роль, бан и т.п.) решается отдельно; НЕ финализировать здесь.
        if only_active:
            participations = [p for p in participations if p.year == config.CURRENT_EVENT_YEAR]
        results.append(build_whois_response(person, participations))
    return results


@router.get(
    "/participation",
    summary="Участие",
    response_model=list[Participation],
)
async def get_participation(
    username: Annotated[str, Depends(verify_credentials)],
    repo: ParticipationRepo = Depends(get_sqla_repo(ParticipationRepo)),
    page: int = Q("page", 1, description="page"),
    page_size: int = Q("page size", 10, description="page_size"),
):
    logger.info(f"Starting task: {username}")
    return await repo.retrieve_all(page=page, page_size=page_size)
