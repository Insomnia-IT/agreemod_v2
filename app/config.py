import logging
import typing
from common.logging_setup import setup_logging, get_logger

from dotenv import load_dotenv
from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict
from traceback_with_variables import ColorSchemes, Format


load_dotenv()


class CodaConfig(BaseSettings):
    api_key: str
    doc_id: str

    model_config = SettingsConfigDict(extra="ignore")

class GristConfig(BaseSettings):
    server: str
    doc_id: str
    api_key: str
    # Страница и секция (виджет) таблицы людей в Grist — задаются настройкой, не хардкодом.
    # По образцу строки человека: .../p/61#a1.s173.r{row}. Страница 61 и секция 173
    # совпали и в боевой базе, и в копии; значения зависят от документа — при смене
    # документа свериться.
    record_page: int = 61
    record_section: int = 173
    # Шаблон ссылки на запись в Grist. Плейсхолдеры: {server}, {doc_id}, {page}, {section}, {row_id}.
    # row_id — это nocode_int_id записи (id строки в Grist).
    # Путь Grist парсится парами ключ/значение (grist-core, decodeUrl): после длинного
    # doc_id нужен ещё один сегмент (slug), иначе "p" уходит в slug, а номер страницы
    # теряется. Сегмент "doc" тут — slug-заглушка (Grist его не проверяет).
    record_url_template: str = "{server}/o/docs/{doc_id}/doc/p/{page}#a1.s{section}.r{row_id}"

class GoogleConfig(BaseSettings):
    api_key: str

class NotionConfig(BaseModel):
    token: str = Field(alias="token")
    write_token: str = Field(alias="write_token")


class PostgresConfig(BaseModel):
    host: str
    port: str
    user: str
    password: str
    name: str
    MIN_POOL_SIZE: int = 5
    MAX_POOL_SIZE: int = 10


class RabbitMQ(BaseModel):
    host: str = "localhost"
    user: str = "guest"
    password: str = "guest"
    web_port: int = 15672
    queue_port: int = 5672
    telegram_queue: str = "telegram"
    # link = f'amqp://guest:guest@localhost/' # TODO: make link right here


class Config(BaseSettings):
    TITLE: str = "Grist API & Integrations"
    DESCRIPTION: str = ""

    DEBUG: bool = False
    TESTING: bool = False

    MAJOR_VERSION: int = 0
    MINOR_VERSION: int = 1
    PATCH_VERSION: int = 7

    cors_origins: typing.Sequence[str] = ()
    cors_origin_regex: typing.Optional[str] = None
    cors_methods: typing.Sequence[str] = ("GET",)
    cors_headers: typing.Sequence[str] = ()

    allowed_hosts: typing.Sequence[str] | None = None

    SMTP_LOG_ENABLED: bool = False
    SMTP_LOG_HOST: str = ""
    SMTP_LOG_PORT: str = ""
    SMTP_LOG_FROM: str = ""
    SMTP_LOG_TO: str = ""
    SMTP_LOG_SUBJECT: str = ""
    SMTP_LOG_USER: str = ""
    SMTP_LOG_PASSWORD: str = ""
    SMTP_LOG_TIMEOUT: str = ""

    coda: CodaConfig
    notion: NotionConfig
    postgres: PostgresConfig
    rabbitmq: RabbitMQ
    grist: GristConfig
    google: GoogleConfig | None = None

    ROUTER_GET_QUERY_CACHE_TIMEOUT: int = 15

    DEFAULT_ADMIN_LOGIN: str
    DEFAULT_ADMIN_PASSWORD: str

    TELEBOT_TOKEN: str = ""

    API_PREFIX: str = "/api/v1"
    API_HOST: str = "127.0.0.1"
    API_PORT: int = 8000

    API_AUTH_USER: str
    API_AUTH_PASSWORD: str

    # Отдельный логин для телеграм-бота (эндпоинт /whois). Если не задан — доступ только по основному API-логину.
    BOT_AUTH_USER: str = ""
    BOT_AUTH_PASSWORD: str = ""

    # Текущий год события. Берётся из настроек, чтобы не вписывать год числом в коде.
    CURRENT_EVENT_YEAR: int = 2026

    model_config = SettingsConfigDict(env_file=".env", case_sensitive=False, env_nested_delimiter="__", extra="ignore")

    @property
    def version(self) -> str:
        return ".".join(map(str, [self.MAJOR_VERSION, self.MINOR_VERSION, self.PATCH_VERSION]))


config = Config()

# def get_main_config():
#     return Config()


setup_logging(logger_name="agreemod")
main_logger = get_logger("agreemod")

# std_handler = logging.StreamHandler(sys.stdout)
# logger.addHandler(std_handler)


traceback_format = Format(
    before=3,
    after=1,
    max_value_str_len=10000,
    max_exc_str_len=1000,
    color_scheme=ColorSchemes.common,
    skip_files_except=[],
    brief_files_except=[],
    custom_var_printers=[
        ("password", lambda v: "...hidden..."),
        ("pswd", lambda v: "...hidden..."),
        (list, lambda v: f"list{v}"),
    ],
)
