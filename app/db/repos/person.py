from datetime import datetime
from typing import List
from uuid import UUID

from sqlalchemy import delete, func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.future import select

from app.db.orm import PersonAppORM
from app.db.repos.base import BaseSqlaRepo
from app.errors import RepresentativeError
from app.models.person import Person
from app.schemas.person import PersonFiltersDTO


class PersonRepo(BaseSqlaRepo[PersonAppORM]):

    @staticmethod
    def _escape_like(term: str) -> str:
        """Экранируем спецсимволы LIKE, чтобы '%' и '_' из запроса не работали как шаблон."""
        return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")

    @staticmethod
    def _exact_filter(term: str):
        """
        ТОЧНОЕ совпадение (без учёта регистра) по позывному, нику, прозвищу,
        телефону и почте. Имя/фамилию сюда НЕ включаем — иначе запрос «Иван»
        считался бы точным совпадением для всех Иванов.
        """
        lowered = term.lower()
        return or_(
            func.lower(PersonAppORM.nickname) == lowered,
            func.lower(PersonAppORM.telegram) == lowered,
            func.lower(PersonAppORM.telegram) == "@" + lowered,
            func.lower(PersonAppORM.phone) == lowered,
            func.lower(PersonAppORM.email) == lowered,
            PersonAppORM.other_names.any(term),  # точное вхождение в массив прозвищ
        )

    @classmethod
    def _fuzzy_filter(cls, term: str):
        """
        Нестрогий поиск подстрокой (без учёта регистра) по именам/позывному/нику/
        прозвищам. Телефон и почту сюда НЕ включаем — по ним только точное совпадение
        (см. _exact_filter), чтобы нельзя было подбором деанонимизировать людей.
        """
        like = f"%{cls._escape_like(term)}%"
        return or_(
            PersonAppORM.telegram.ilike(like, escape="\\"),
            PersonAppORM.nickname.ilike(like, escape="\\"),
            PersonAppORM.name.ilike(like, escape="\\"),
            PersonAppORM.first_name.ilike(like, escape="\\"),
            PersonAppORM.last_name.ilike(like, escape="\\"),
            func.array_to_string(PersonAppORM.other_names, " ").ilike(like, escape="\\"),
        )

    def query(
        self,
        nocode_int_id: int = None,
        idIn: List[UUID] = None,
        limit: int = None,
        page: int = None,
        from_date: datetime = None,
        filters: PersonFiltersDTO = None,
    ):
        query = select(PersonAppORM)
        if nocode_int_id:
            query = query.filter_by(nocode_int_id=nocode_int_id)
        if idIn:
            query = query.where(PersonAppORM.id.in_(idIn))
        if page and limit:
            offset = (page - 1) * limit
            query = query.limit(limit).offset(offset)
        if from_date:
            query = query.where(PersonAppORM.last_updated > from_date)
        if filters and filters.strict:
            if filters.telegram:
                query = query.where(func.lower(PersonAppORM.telegram) == func.lower(filters.telegram))
            if filters.phone:
                query = query.filter_by(phone=filters.phone)
            if filters.email:
                query = query.filter_by(email=filters.email)
        elif filters:
            if filters.telegram:
                query = query.where(PersonAppORM.telegram.ilike(f"%{filters.telegram}%"))
            if filters.phone:
                query = query.where(PersonAppORM.phone.ilike(f"%{filters.phone}%"))
            if filters.email:
                query = query.where(PersonAppORM.email.ilike(f"%{filters.email}%"))

        return query

    async def retrieve(self, nocode_int_id, filters: PersonFiltersDTO) -> Person:
        filters.strict = True
        result: PersonAppORM = await self.session.scalar(self.query(nocode_int_id=nocode_int_id, filters=filters))
        if result is None:
            return None
        return result.to_model()

    async def retrieve_all(self, page: int = None, page_size: int = None, from_date: datetime = None) -> List[Person]:
        results = await self.session.scalars(self.query(limit=page_size, page=page, from_date=from_date))
        if not results:
            return []
        return [result.to_model() for result in results]

    async def create(self, data: Person):
        new_person = PersonAppORM.to_orm(data)
        self.session.add(new_person)
        try:
            await self.session.flush([new_person])
        except IntegrityError as e:
            raise RepresentativeError(
                "Person already exists",
                detail=f"{e.__class__.__name__}: {e}",
                status_code=422,
            )
        return data

    async def update(self, data: Person):
        await self.session.merge(PersonAppORM.to_orm(data))
        await self.session.flush()

    async def delete_by_notion_id(self, notion_id):
        await self.session.execute(delete(PersonAppORM).where(PersonAppORM.notion_id == notion_id))

    async def delete(self, id):
        await self.session.execute(delete(PersonAppORM).where(PersonAppORM.id == id))

    async def retrieve_many(self, idIn: List[UUID] = None, filters: PersonFiltersDTO = None, page: int = None, page_size: int = None) -> list[Person]:
        result = await self.session.scalars(self.query(idIn=idIn, filters=filters, page=page, limit=page_size))
        return [x.to_model() for x in result]

    def _whois_query(self, where, limit: int):
        return select(PersonAppORM).where(where).where(PersonAppORM.deleted.isnot(True)).limit(limit)

    async def search_exact(self, term: str, limit: int) -> list[Person]:
        """Точное совпадение (для /whois): позывной/ник/прозвище/телефон/почта."""
        result = await self.session.scalars(self._whois_query(self._exact_filter(term), limit))
        return [x.to_model() for x in result]

    async def search_fuzzy(self, term: str, limit: int) -> list[Person]:
        """Нестрогий поиск подстрокой (для /whois), если точного совпадения нет."""
        result = await self.session.scalars(self._whois_query(self._fuzzy_filter(term), limit))
        return [x.to_model() for x in result]
