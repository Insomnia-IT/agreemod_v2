"""Тесты построения SQL для /whois-поиска (реальные фильтры, без выполнения в БД)."""
from sqlalchemy.dialects import postgresql

from app.db.repos.person import PersonRepo


def _sql(where) -> str:
    # компилируем само условие (WHERE), а не select(...) — иначе в SELECT попадут все
    # колонки модели (phone/email/first_name и т.д.) и негативные проверки сломаются.
    return str(where.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})).lower()


def test_fuzzy_filter_covers_name_fields_with_ilike():
    sql = _sql(PersonRepo._fuzzy_filter("иван"))
    for column in ("telegram", "nickname", "name", "first_name", "last_name"):
        assert f"person.{column}" in sql
    assert "array_to_string(person.other_names" in sql
    assert "ilike" in sql
    assert "escape" in sql  # шаблонные символы экранируются


def test_fuzzy_filter_excludes_phone_and_email():
    # по телефону/почте нестрогого поиска нет (только точное совпадение)
    sql = _sql(PersonRepo._fuzzy_filter("иван"))
    assert "person.phone" not in sql
    assert "person.email" not in sql


def test_exact_filter_is_equality_on_contact_and_callsign():
    sql = _sql(PersonRepo._exact_filter("дым"))
    assert "lower(person.nickname) =" in sql
    assert "lower(person.telegram) =" in sql
    assert "lower(person.phone) =" in sql
    assert "lower(person.email) =" in sql
    assert "any (person.other_names)" in sql  # точное вхождение в массив прозвищ
    # точный фильтр не использует подстрочный поиск
    assert "ilike" not in sql
    # имя/фамилия НЕ участвуют в точном совпадении
    assert "person.first_name" not in sql
    assert "person.last_name" not in sql


def test_like_wildcards_are_escaped():
    sql = _sql(PersonRepo._fuzzy_filter("50%_off"))
    assert "escape" in sql
