"""
Тест сборки ответа /whois: приватные поля НЕ отдаются, участия отдаются плоским
списком (год/служба/роль/статус), удалённые отсеиваются, ссылка на Grist — из настроек.
"""
from types import SimpleNamespace

from app.models.person import Person
from app.utils.whois import WHOIS_MAX_MATCHES, build_whois_response, is_searchable_term


def _person() -> Person:
    return Person(
        name="Иван",  # общее поле name (по решению Николая отдаём его и first_name)
        first_name="Иван",
        last_name="Петров",  # фамилия — отдельным полем НЕ отдаётся
        nickname="Сокол",  # позывной
        other_names=["Ваня"],
        telegram="@ivan",
        phone="+79990001122",  # телефон — НЕ должен попасть в ответ
        email="ivan@example.org",  # почта — НЕ должна попасть в ответ
        nocode_int_id=42,
    )


def _part(year, direction, role, status="состоялось", deleted=False):
    # SimpleNamespace, чтобы не завязываться на enum ролей/статусов (грузятся из БД)
    return SimpleNamespace(
        year=year,
        direction=SimpleNamespace(name=direction),
        role=role,
        status=status,
        deleted=deleted,
    )


def test_whois_excludes_phone_email_lastname():
    resp = build_whois_response(_person(), [_part(2024, "Кухня", "волонтёр")])
    dumped = resp.model_dump()
    blob = str(dumped)
    assert "+79990001122" not in blob
    assert "ivan@example.org" not in blob
    assert "Петров" not in blob
    assert dumped["nickname"] == "Сокол"
    assert dumped["name"] == "Иван"
    assert dumped["first_name"] == "Иван"
    # приватных ключей в схеме нет (фамилия отдельным полем не отдаётся)
    for key in ("phone", "email", "last_name", "lastname"):
        assert key not in dumped


def test_whois_participations_flat_with_fields_sorted_desc():
    parts = [
        _part(2023, "Кухня", "волонтёр", status="состоялось"),
        _part(2024, "Сцена", "организатор", status="подтверждён"),
    ]
    resp = build_whois_response(_person(), parts)
    years = [p.year for p in resp.participations]
    assert years == [2024, 2023]  # по убыванию
    first = resp.participations[0]
    assert first.direction == "Сцена"  # имя службы, не UUID
    assert first.role == "организатор"
    assert first.status == "подтверждён"


def test_whois_filters_deleted_participations():
    parts = [
        _part(2024, "Сцена", "организатор"),
        _part(2022, "Старое", "волонтёр", deleted=True),
    ]
    resp = build_whois_response(_person(), parts)
    assert [p.year for p in resp.participations] == [2024]


def test_whois_grist_url_from_settings():
    resp = build_whois_response(_person(), [])
    assert resp.grist_url is not None
    assert "42" in resp.grist_url  # row_id = nocode_int_id


def test_grist_url_opens_people_page_and_section_from_settings(monkeypatch):
    # ссылка ведёт на страницу людей (/p/{page}) и нужную секцию/строку,
    # всё берётся из настройки, а не хардкодится
    from app.config import config
    from app.utils.whois import grist_record_url

    monkeypatch.setattr(config.grist, "server", "https://g.example/")
    monkeypatch.setattr(config.grist, "doc_id", "DOC123")
    monkeypatch.setattr(config.grist, "record_page", 61)
    monkeypatch.setattr(config.grist, "record_section", 173)
    monkeypatch.setattr(
        config.grist,
        "record_url_template",
        "{server}/o/docs/{doc_id}/doc/p/{page}#a1.s{section}.r{row_id}",
    )
    # slug-сегмент ("doc") обязателен, иначе Grist съедает "p" как slug и страница не откроется
    assert grist_record_url(2) == "https://g.example/o/docs/DOC123/doc/p/61#a1.s173.r2"


def test_grist_url_page_and_section_are_not_hardcoded(monkeypatch):
    from app.config import config
    from app.utils.whois import grist_record_url

    monkeypatch.setattr(config.grist, "record_page", 99)
    monkeypatch.setattr(config.grist, "record_section", 7)
    monkeypatch.setattr(
        config.grist,
        "record_url_template",
        "{server}/o/docs/{doc_id}/doc/p/{page}#a1.s{section}.r{row_id}",
    )
    url = grist_record_url(5)
    assert "/p/99#" in url
    assert ".s7.r5" in url


def test_whois_max_matches_is_small():
    assert WHOIS_MAX_MATCHES == 3


def test_whois_short_query_not_searchable():
    assert is_searchable_term("ab") is False
    assert is_searchable_term("abc") is True
