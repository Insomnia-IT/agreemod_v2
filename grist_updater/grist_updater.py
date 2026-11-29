# sync_module.py
import aiohttp
import psycopg2
from psycopg2.extras import execute_values
from datetime import datetime, timezone, timedelta
from grist_updater.config import config as app_config, main_logger
from typing import Dict, List, Optional, Union
import json
import uuid
from uuid import UUID
import aio_pika
from pathlib import Path
import logging
import os
from dictionaries import Gender, FeedType
from database.meta import async_session
from database.repo.sync_states import SyncStateRepo

# Reuse logging configured in grist_updater.config.
logger = main_logger

# Set RabbitMQ related loggers to WARNING level
for name in (
    "aio_pika",
    "aiormq",
    "aio_pika.connection",
    "aio_pika.channel",
    "aio_pika.exchange",
    "aiormq.connection",
    "aiormq.channel",
):
    logging.getLogger(name).setLevel(logging.WARNING)



# Special constant to indicate record should be skipped
SKIP_RECORD = object()

class DELETE_RECORD:
    def __init__(self, reason: Optional[str] = None):
        self.reason = reason

    def __str__(self) -> str:
        return f"{self.reason})"

RESTORE_RECORD = object()

class GristSync:
    def __init__(self):
        self.status_mapping: Dict[int, str] = {}  # {grist_status_id: status_code}
        self.roles: List[str] = []
        self.badges_map: Dict[int, str] = {}
        self.roles_mapping: Dict[str, str] = {}
        self.arrival_mapping: Dict[int, str] = {}  # {grist_arrival_type_id: arrival_type_code}
        self.last_sync = {}
        self._loaded_sync_state = {}
        self.rabbitmq_publisher = None

    async def _load_sync_state(self) -> Dict[str, float]:
        try:
            async with async_session() as session:
                repo = SyncStateRepo(session)
                states = await repo.get_all()
                return {
                    state.table_name: state.last_sync.timestamp()
                    for state in states
                    if state.last_sync
                }
        except Exception as e:
            logger.error(f"Ошибка загрузки состояния: {e}")
            return {}
    
    async def _save_sync_state(self):
        try:
            async with async_session() as session:
                repo = SyncStateRepo(session)
                for table_name, sync_time in self.last_sync.items():
                    expected_sync_time = self._loaded_sync_state.get(table_name)
                    saved = await repo.update_if_unchanged(
                        table_name,
                        datetime.fromtimestamp(sync_time),
                        (
                            datetime.fromtimestamp(expected_sync_time)
                            if expected_sync_time is not None
                            else None
                        ),
                    )
                    if not saved:
                        logger.warning(
                            "Sync state for %s changed while the cycle was running; "
                            "keeping the database value",
                            table_name,
                        )

        except Exception as e:
            logger.error(f"Ошибка сохранения состояния: {e}")
            raise

    async def init_sync_state(self):
        self.last_sync = await self._load_sync_state()
        self._loaded_sync_state = self.last_sync.copy()

    @staticmethod
    def get_pg_connection():
        """Подключение к PostgreSQL"""
        return psycopg2.connect(
            dbname=app_config.postgres.name,
            user=app_config.postgres.user,
            password=app_config.postgres.password,
            host=app_config.postgres.host,
            port=app_config.postgres.port
        )

    async def fetch_grist_data(self, table_name: str) -> List[Dict]:
        """Получение данных через SQL API с использованием sql_query"""
        config = next(t for t in TABLES_CONFIG if t['grist_table'] == table_name)
        url = f"{app_config.grist.server}/api/docs/{app_config.grist.doc_id}/sql"
        headers = {"Authorization": f"Bearer {app_config.grist.api_key}"}
        
        base_query = config['sql_query']
        last_sync = self.last_sync.get(table_name)
        
        # Добавляем фильтр по времени, если есть
        where_clause = ""
        where_clause = f"WHERE {table_name}.updated_at >= {last_sync-300}" if last_sync else ""
        full_query = f"{base_query} {where_clause}"
        logger.info(full_query)
        
        params = {"q": full_query}
        
        async with aiohttp.ClientSession() as session:
            async with session.get(url, headers=headers, params=params) as resp:
                if resp.status != 200:
                    error = await resp.text()
                    raise Exception(f"SQL Error ({resp.status}): {error}")
                return await resp.json()

    async def fetch_grist_table(self, table_name: str) -> List[Dict]:
        """Получение данных из таблицы Grist"""
        url = f"{app_config.grist.server}/api/docs/{app_config.grist.doc_id}/tables/{table_name}/records"
        headers = {"Authorization": f"Bearer {app_config.grist.api_key}"}
        
        async with aiohttp.ClientSession() as session:
            async with session.get(url, headers=headers) as resp:
                if resp.status != 200:
                    raise Exception(f"Ошибка запроса: {resp.status}")
                data = await resp.json()
                return data.get('records', [])
            
    async def fetch_column_choices(self, table_name: str, column_name: str) -> List[str]:
        """Получение вариантов ролей из метаданных колонки"""
        url = f"{app_config.grist.server}/api/docs/{app_config.grist.doc_id}/tables/{table_name}/columns"
        headers = {"Authorization": f"Bearer {app_config.grist.api_key}"}
        
        async with aiohttp.ClientSession() as session:
            async with session.get(url, headers=headers) as resp:
                if resp.status != 200:
                    raise Exception(f"Ошибка: {resp.status}")
                data = await resp.json()
                for col in data.get('columns', []):
                    if col['id'] == column_name:
                        widget_options = json.loads(col['fields'].get('widgetOptions', '{}'))
                        return widget_options.get('choices', [])
                return []
            
    async def _fetch_badges_mapping(self):
        """Получение связи nocode_int_id → badge_id из PostgreSQL"""
        conn = self.get_pg_connection()
        try:
            with conn.cursor() as cursor:
                cursor.execute("SELECT nocode_int_id, id FROM badge")
                self.badges_map = {row[0]: row[1] for row in cursor.fetchall()}
        finally:
            conn.close()
            
    async def update_utility_data(self):
        # 2. Получение статусов из таблицы Engagement
        participations = await self.fetch_grist_table('Engagement_status')
        self.status_mapping = {
             p['id']: {
                 "code": p['fields'].get('code'),
                 "name": p['fields'].get('status'),
                 "to_list": p['fields'].get('to_list', True),
                 "comment": p['fields'].get('description')
             }
            for p in participations
            if p['fields'].get('code') and p['fields'].get('status')
        }

        roles = await self.fetch_grist_table('Roles')
        self.roles_mapping = {
            p['id']: {
                "code":p['fields']['Code'],
                "name":p['fields']['Name']}
            for p in roles
            if p['fields'].get('Code') and p['fields'].get('Name')
        }

        # Fetch arrival types
        arrival_types = await self.fetch_grist_table('Arrival_type')
        self.arrival_mapping = {
            p['id']: {
                "code":p['fields']['code'],
                "name":p['fields']['title']}
            for p in arrival_types
            if p['fields'].get('code') and p['fields'].get('title')
        }
        logger.info(self.arrival_mapping)

        try:
            await self._insert_roles()
        except Exception:
            pass

        try:
            await self._insert_participation_statuses()
        except Exception:
            pass

    async def _insert_roles(self):
        """Вставка ролей в PostgreSQL"""
        conn = self.get_pg_connection()
        try:
            with conn.cursor() as cursor:
                execute_values(
                    cursor,
                    "INSERT INTO participation_role (code, name) VALUES %s",
                    [(role['code'], role['name']) for key, role in self.roles_mapping.items()],
                    template="(%s, %s)"
                )
                conn.commit()
        finally:
            conn.close()

    async def _insert_participation_statuses(self):
        """Вставка статусов участия в PostgreSQL"""
        conn = self.get_pg_connection()
        try:
            with conn.cursor() as cursor:
                for status_id, status in self.status_mapping.items():
                    try:
                        cursor.execute(
                            """
                            INSERT INTO participation_status (code, name, to_list, comment)
                            VALUES (%s, %s, %s, %s)
                            ON CONFLICT (code) DO UPDATE SET
                                name = EXCLUDED.name,
                                to_list = EXCLUDED.to_list,
                                comment = EXCLUDED.comment
                            """,
                            (
                                status.get('code'),
                                status.get('name'),
                                status.get('to_list', True),  # Default to True if not specified
                                status.get('comment')
                            )
                        )
                        conn.commit()
                    except Exception as e:
                        logger.error(f"Error inserting status {status_id}: {e}")
                        conn.rollback()
                        continue
        finally:
            conn.close()

    def order_tables_by_dependencies(self, tables: List[Dict]) -> List[Dict]:
        """Топологическая сортировка таблиц"""
        visited = set()
        ordered = []

        def visit(table):
            if table['grist_table'] not in visited:
                visited.add(table['grist_table'])
                for dep in table.get('dependencies', []):
                    dep_table = next(t for t in tables if t['grist_table'] == dep)
                    visit(dep_table)
                ordered.append(table)

        for table in tables:
            visit(table)
        return ordered

    async def init_rabbitmq(self):
        """Initialize RabbitMQ publisher"""
        if not self.rabbitmq_publisher:
            try:
                rabbitmq_host = os.getenv('RABBITMQ__HOST', 'rabbitmq')
                rabbitmq_user = os.getenv('RABBITMQ__USER', 'guest')
                rabbitmq_password = os.getenv('RABBITMQ__PASSWORD', 'guest')
                rabbitmq_port = os.getenv('RABBITMQ__QUEUE_PORT', '5672')
                rabbitmq_url = f"amqp://{rabbitmq_user}:{rabbitmq_password}@{rabbitmq_host}:{rabbitmq_port}/"
                
                self.rabbitmq_publisher = await aio_pika.connect_robust(
                    rabbitmq_url,
                    timeout=30,
                    reconnect_interval=5
                )
                logger.info("Successfully connected to RabbitMQ")
            except Exception as e:
                logger.error(f"Failed to connect to RabbitMQ: {e}")
                raise

    async def close_rabbitmq(self):
        """Close RabbitMQ connection"""
        if self.rabbitmq_publisher:
            await self.rabbitmq_publisher.close()

    async def publish_delete_message(self, table_name: str, record_id: int, reason: Optional[str] = None):
        """Publish delete message to RabbitMQ"""
        if not self.rabbitmq_publisher:
            await self.init_rabbitmq()

        channel = await self.rabbitmq_publisher.channel()
        message = {
            "table_name": table_name,
            "id": record_id,
            "reason": reason
        }
        await channel.default_exchange.publish(
            aio_pika.Message(body=json.dumps(message).encode()),
            routing_key="delete_records"
        )
        #logger.info(f"Published delete message for record {record_id} in table {table_name}")

    async def publish_restore_message(self, table_name: str, record_id: int):
        """Publish restore message to RabbitMQ"""
        if not self.rabbitmq_publisher:
            await self.init_rabbitmq()

        channel = await self.rabbitmq_publisher.channel()
        message = {
            "table_name": table_name,
            "id": record_id
        }
        await channel.default_exchange.publish(
            aio_pika.Message(body=json.dumps(message).encode()),
            routing_key="restore_records"
        )
        #logger.info(f"Published restore message for record {record_id} in table {table_name}")

    async def publish_create_participations_message(self, record_id: int):
        """Publish create participations message to RabbitMQ"""
        if not self.rabbitmq_publisher:
            await self.init_rabbitmq()

        channel = await self.rabbitmq_publisher.channel()
        message = {
            "id": record_id
        }

        await channel.default_exchange.publish(
            aio_pika.Message(body=json.dumps(message).encode()),
            routing_key="create_participations"
        )
        logger.info(f"Published create participations message for record {record_id}")

    async def sync_table(self, config: Dict):
        """Основной метод синхронизации для одной таблицы"""
        records = await self.fetch_grist_data(config['grist_table'])
        records = records.get('records')
        
        if not records:
            return
        
        context = {
            "status_mapping": self.status_mapping,
            "roles_mapping": self.roles_mapping,
            "badges_map": self.badges_map,
            'arrivals_mapping': self.arrival_mapping,
            "roles": self.roles
        }

        # Преобразование данных
        transformed = []
        for record in records:
            try:
                deleted = self._get_nested_value(record, 'fields.to_delete')
                record_id = self._get_nested_value(record, 'fields.id')
                result = self._transform_record(record, config['field_mapping'], config.get('transformations'), context)
                if deleted is None:
                    if result is SKIP_RECORD:
                        continue
                    elif isinstance(result, DELETE_RECORD):
                        # Send delete message to RabbitMQ with reason
                        await self.publish_delete_message(config['grist_table'], record_id, result.reason)
                        continue
                    else:
                        transformed.append(result)
                if deleted:
                    if result is SKIP_RECORD or isinstance(result, DELETE_RECORD):
                        continue
                    # Publish restore message
                    else:
                        await self.publish_restore_message(config['grist_table'], record_id)
                        continue
            except Exception as e:
                #print(f"Error transforming record {record}: {e}")
                continue

        if transformed:
            logger.info(transformed[0])

            # Вставка в PostgreSQL
            conn = self.get_pg_connection()
            try:
                with conn.cursor() as cursor:
                    execute_values(
                        cursor,
                        config['insert_query'],
                        transformed,
                        template=config['template']
                    )
                    conn.commit()
            except Exception as e:
                logger.error(e)
                raise e
            finally:
                conn.close()

        if 'additional_queries' in config:
            conn = self.get_pg_connection()
            try:
                with conn.cursor() as cursor:
                    for query_config in config['additional_queries']:
                        for record in records:
                            if query_config['type'] == 'directions':
                                # Получаем nocode_int_id бейджа и team_list
                                badge_nocode_id = self._get_nested_value(record, 'fields.id')
                                team_list_raw = self._get_nested_value(record, 'fields.directions_ref') or []

                                if isinstance(team_list_raw, str):
                                    # Handle empty string case
                                    if not team_list_raw.strip('[]'):
                                        team_list = []
                                    else:
                                        try:
                                            team_list = list(map(int, team_list_raw.strip('[]').split(',')))
                                        except ValueError:
                                            # Grist returns AltText('...') or similar when a
                                            # reference cell points to a deleted/missing row.
                                            logger.warning(
                                                f"Badge {badge_nocode_id}: could not parse "
                                                f"directions_ref {team_list_raw!r} as int list, "
                                                f"treating as no directions"
                                            )
                                            team_list = []
                                elif isinstance(team_list_raw, dict):
                                    continue
                                else:
                                    team_list = team_list_raw

                                # Apply transformation if exists
                                if 'transformations' in query_config and 'fields.directions_ref' in query_config['transformations']:
                                    team_list_raw = query_config['transformations']['fields.directions_ref'](team_list_raw, context)

                                # Преобразуем список в строку формата PostgreSQL ARRAY
                                team_list_str = "{" + ",".join(map(str, team_list)) + "}"                  

                                # Выполняем запрос для текущего бейджа
                                cursor.execute(
                                    query_config['insert_query'],
                                    (badge_nocode_id, team_list_str, badge_nocode_id)
                                )
                            elif query_config['type'] == 'parent':
                                # Get badge ID and parent ID
                                badge_nocode_id = self._get_nested_value(record, 'fields.id')
                                parent_id = self._get_nested_value(record, 'fields.parent')

                                # Apply transformation if exists
                                if 'transformations' in query_config and 'fields.parent' in query_config['transformations']:
                                    parent_id = query_config['transformations']['fields.parent'](parent_id, context)

                                # Always execute — NULL parent_id clears a stale relationship,
                                # non-NULL sets it. Skipping when None would leave stale parent_ids
                                # in the DB after a parent is removed in Grist.
                                cursor.execute(
                                    query_config['insert_query'],
                                    (parent_id, badge_nocode_id)
                                )
                    conn.commit()
            finally:
                conn.close()

        # Stamp last_sync only after both the main insert AND all additional_queries
        # have committed successfully. If either fails the exception propagates and
        # last_sync is not advanced, so the next cycle will re-fetch and retry.
        self.last_sync[config['grist_table']] = datetime.now().timestamp()

    async def sync_directions_2026(self):
        """Check changes in Direction and publish events"""
        url = f"{app_config.grist.server}/api/docs/{app_config.grist.doc_id}/sql"
        headers = {"Authorization": f"Bearer {app_config.grist.api_key}"}

        last_sync = self.last_sync.get("Direction")

        where_clause = (
            f"WHERE Direction.updated_at > {last_sync}"
            if last_sync
            else ""
        )

        query = f"SELECT * FROM Direction  {where_clause}"

        async with aiohttp.ClientSession() as session:
            async with session.get(
                url,
                headers=headers,
                params={"q": query},
            ) as resp:
                if resp.status != 200:
                    error = await resp.text()
                    raise Exception(f"SQL Error ({resp.status}): {error}")

                data = await resp.json()

        records = data.get("records")

        if not records:
            return

        for record in records:
            record_id = self._get_nested_value(record, "fields.id")

            if record_id is None:
                continue

            await self.publish_create_participations_message(record_id)

        self.last_sync["Direction"] = max(
            record["fields"].get("updated_at", 0)
            for record in records
        )

    def _transform_record(
        self, 
        record: Dict, 
        mapping: Dict, 
        transformations: Dict,
        context: Dict  # Добавляем контекст
    ) -> tuple:
        """Преобразование структуры записи с контекстом"""
        # First apply all transformations to all fields that have them
        #print(f"Record before: {record}")
        for grist_field, transform_func in transformations.items():
            value = self._get_nested_value(record, grist_field)
            try:
                transformed_value = transform_func(value, context)
            except Exception as e:
                logger.error(f"Error transforming field '{grist_field}' with value '{value}': {str(e)}")
            
            # If any field transformation returns SKIP_RECORD or DELETE_RECORD, return immediately
            if transformed_value is SKIP_RECORD:
                return SKIP_RECORD
            elif isinstance(transformed_value, DELETE_RECORD):
                return transformed_value
            
            # Update the record with transformed value, maintaining the nested structure
            keys = grist_field.split('.')
            current = record
            for key in keys[:-1]:
                if key not in current:
                    current[key] = {}
                current = current[key]
            current[keys[-1]] = transformed_value

        # Then create the final tuple only for fields in mapping
        #print(f"Record after: {record}")
        transformed = []
        for grist_field, pg_field in mapping.items():
            value = self._get_nested_value(record, grist_field)
            transformed.append(value)
            
        return tuple(transformed)

    @staticmethod
    def _get_nested_value(data: Dict, path: str):
        """Получение значения из вложенных полей (например: 'fields.updated_at')"""
        keys = path.split('.')
        value = data
        for key in keys:
            value = value.get(key, None)
            if value is None:
                break
        return value

def _safe_other_names(x):
    """Convert other_names to PostgreSQL array literal.
    
    If the value contains braces, skip it entirely (return None).
    Otherwise apply the original formatting logic.
    """
    if not x:
        return None
    if '{' in str(x) or '}' in str(x) or '"' in str(x):
        return None
    return "{" + x.replace('"', '\"').replace("'", "\\'") + "}"

TABLES_CONFIG = [
    {
        'grist_table': 'Teams',
        'insert_query': """
            INSERT INTO direction (
                id, name, type, first_year, last_year, nocode_int_id, last_updated
            ) VALUES %s
            ON CONFLICT (nocode_int_id) 
            DO UPDATE SET
                name = EXCLUDED.name,
                type = EXCLUDED.type,
                first_year = EXCLUDED.first_year,
                last_year = EXCLUDED.last_year,
                last_updated = EXCLUDED.last_updated
        """,
        'sql_query': "SELECT * FROM Teams",
        'template': "(%s, %s, %s, %s, %s, %s, %s)",
        'field_mapping': {
            'fields.UUID': 'id',
            'fields.team_name': 'name',
            'fields.type_of_team': 'type',
            'fields.year_of_establishment_': 'first_year',
            'fields.last_year': 'last_year',
            'fields.id': 'nocode_int_id',
            'fields.updated_at': 'last_updated'
        },
        'transformations': {
            'fields.UUID': lambda x, ctx: str(uuid.uuid4()) if not x else x,
            'fields.last_year': lambda x, ctx: x if type(x) is not dict else None,
            'fields.updated_at': lambda x, ctx: datetime.now(tz=timezone(timedelta(hours=3))).strftime('%Y-%m-%d %H:%M:%S'),
            'fields.team_name': lambda x, ctx: x if x else DELETE_RECORD(reason='Empty team_name'),
            'fields.type_of_team': lambda x, ctx: x if x else DELETE_RECORD(reason='Empty type'),
        },
        'dependencies': []
    },
    {
        'grist_table': 'Engagement',
        'insert_query': """
            INSERT INTO participation (
                id, year, role_code, status_code, person_id, direction_id, last_updated, nocode_int_id
            ) VALUES %s
            ON CONFLICT (nocode_int_id) 
            DO UPDATE SET
                year = EXCLUDED.year,
                role_code = EXCLUDED.role_code,
                status_code = EXCLUDED.status_code,
                person_id = EXCLUDED.person_id,
                direction_id = EXCLUDED.direction_id,
                last_updated = EXCLUDED.last_updated,
                nocode_int_id = EXCLUDED.nocode_int_id
        """,
        'sql_query': "SELECT Engagement.*, People.name as people_table_name, Teams.team_name as team_table_name, Teams.type_of_team as team_type FROM Engagement LEFT JOIN People ON Engagement.person = People.id LEFT JOIN Teams ON Engagement.team = Teams.id",
        'template': "(%s, %s, %s, %s, %s, %s, %s, %s)",
        'field_mapping': {
            'fields.UUID': 'id',
            'fields.year': 'year',
            'fields.role': 'role_code',
            'fields.status': 'status_code',
            'fields.person': 'person_id',
            'fields.team': 'direction_id',
            'fields.updated_at': 'last_updated',
            'fields.id': 'nocode_int_id',
#            'fields.people_table_name': 'people_table_name',
#            'fields.team_table_name': 'team_table_name',
        },
        'transformations': {
            'fields.UUID': lambda x, ctx: str(uuid.uuid4()) if not x else x,
            'fields.year': lambda x, ctx: x if isinstance(x, int) and x!= 0 else DELETE_RECORD(reason='Invalid or empty year'),
            'fields.status': lambda x, ctx: ctx['status_mapping'].get(x, None).get('code', None) if ctx['status_mapping'].get(x, None) != None else DELETE_RECORD(reason='Invalid status mapping'),
            'fields.role': lambda x, ctx: ctx['roles_mapping'].get(x, None).get('code',None) if ctx['roles_mapping'].get(x, None) != None else DELETE_RECORD(reason='Invalid role mapping'),
            'fields.updated_at': lambda x, ctx: datetime.now(tz=timezone(timedelta(hours=3))).strftime('%Y-%m-%d %H:%M:%S'),
            'fields.person': lambda x, ctx: x if x != 0 and isinstance(x, int) else DELETE_RECORD(reason='Invalid person ID'),
            'fields.team': lambda x, ctx: x if x != 0 and isinstance(x, int) else DELETE_RECORD(reason='Invalid team ID'),
            'fields.people_table_name': lambda x, ctx: x if (x is not None and x != "" and x != 0) else DELETE_RECORD(reason='Person is Invalid and marked for delete'),
            'fields.team_table_name': lambda x, ctx: x if (x is not None and x != "" and x != 0) else DELETE_RECORD(reason='Team is Invalid and marked for delete'),
            'fields.team_type': lambda x, ctx: x if (x is not None and x != "" and x != 0) else DELETE_RECORD(reason='Team has invalid type and is not in database'),
        },
        'dependencies': ['People', 'Teams']
    },
    {
        'grist_table': 'People',
        'insert_query': """
            INSERT INTO person (
                id, name, last_name, first_name, nickname, other_names, 
                telegram, phone, email, gender, birth_date, city, comment, 
                nocode_int_id, last_updated, banned
            ) VALUES %s
            ON CONFLICT (nocode_int_id) 
            DO UPDATE SET
                name = EXCLUDED.name,
                last_name = EXCLUDED.last_name,
                first_name = EXCLUDED.first_name,
                nickname = EXCLUDED.nickname,
                other_names = EXCLUDED.other_names,
                telegram = EXCLUDED.telegram,
                phone = EXCLUDED.phone,
                email = EXCLUDED.email,
                gender = EXCLUDED.gender,
                birth_date = EXCLUDED.birth_date,
                city = EXCLUDED.city,
                comment = EXCLUDED.comment,
                last_updated = EXCLUDED.last_updated,
                banned = EXCLUDED.banned
        """,
        'sql_query': "SELECT * FROM People",
        'template': "(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
        'field_mapping': {
            'fields.ntn_id': 'id',
            'fields.name': 'name',
            'fields.last_name': 'last_name',
            'fields.first_name': 'first_name',
            'fields.nickname': 'nickname',
            'fields.other_names': 'other_names',
            'fields.telegram': 'telegram',
            'fields.phone': 'phone',
            'fields.email': 'email',
            'fields.gender': 'gender',
            'fields.birth_date': 'birth_date',
            'fields.city': 'city',
            'fields.comment': 'comment',
            'fields.id': 'nocode_int_id',
            'fields.updated_at': 'last_updated',
            'fields.isInBL': 'banned'
        },
        'transformations': {
            'fields.name': lambda x, ctx: x if x else DELETE_RECORD(reason='Empty name'),
            'fields.ntn_id': lambda x, ctx: str(uuid.uuid4()) if not x else x,
            'fields.birth_date': lambda x, ctx: datetime.fromtimestamp(x).strftime('%Y-%m-%d') if x else None,
            'fields.updated_at': lambda x, ctx: datetime.now(tz=timezone(timedelta(hours=3))).strftime('%Y-%m-%d %H:%M:%S'),
            'fields.other_names': lambda x, ctx: _safe_other_names(x),
            'fields.isInBL': lambda x, ctx: False if x == 'Нет' or x is None else True,
            'fields.gender': lambda x, ctx: x if x in ['М', 'Ж', 'др.'] else None,
        },
        'dependencies': []
    },
    {
        'grist_table': 'Badge_yearly',
        'insert_query': """
            INSERT INTO badge (
                id, name, last_name, first_name, gender, 
                phone, diet, feed, batch, role_code,
                comment, nocode_int_id, last_updated,
                occupation, person_id, photo, child, number, ticket
            ) VALUES %s
            ON CONFLICT (nocode_int_id) DO UPDATE SET
                name = EXCLUDED.name,
                last_name = EXCLUDED.last_name,
                first_name = EXCLUDED.first_name,
                gender = EXCLUDED.gender,
                phone = EXCLUDED.phone,
                diet = EXCLUDED.diet,
                feed = EXCLUDED.feed,
                batch = EXCLUDED.batch,
                role_code = EXCLUDED.role_code,
                comment = EXCLUDED.comment,
                last_updated = EXCLUDED.last_updated,
                occupation = EXCLUDED.occupation,
                person_id = EXCLUDED.person_id,
                photo = EXCLUDED.photo,
                child = EXCLUDED.child,
                number = EXCLUDED.number,
                ticket = EXCLUDED.ticket
        """,
        'additional_queries': [
            {
                'type': 'directions',
                'insert_query': """
                    -- Удаляем старые связи
                    DELETE FROM badge_directions
                    WHERE badge_id = %s;

                    -- Вставляем новые связи
                    INSERT INTO badge_directions (badge_id, direction_id)
                    SELECT b.nocode_int_id, d.nocode_int_id
                    FROM UNNEST(%s::INT[]) AS grist_direction_id
                    JOIN direction d ON d.nocode_int_id = grist_direction_id
                    CROSS JOIN badge b
                    WHERE b.nocode_int_id = %s;
                """,
                'fields': ['fields.id', 'fields.directions_ref'],
                'transformations': {
                    'fields.directions_ref': lambda x, ctx: x if isinstance(x, list) else [],
                }
            },
            {
                'type': 'parent',
                'insert_query': """
                    UPDATE badge
                    SET parent_id = (SELECT nocode_int_id FROM badge WHERE nocode_int_id = %s)
                    WHERE nocode_int_id = %s;
                """,
                'fields': ['fields.id', 'fields.parent'],
                'transformations': {
                    'fields.parent': lambda x, ctx: x if x != 0 and isinstance(x, int) else None,
                }
            }
        ],
        'sql_query': "SELECT Badge_yearly.*, People.to_delete as person_to_delete FROM Badge_yearly LEFT JOIN People ON Badge_yearly.person = People.id", 
        'template': "(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
        'field_mapping': {
            'fields.UUID': 'id',
            'fields.name': 'name',
            'fields.last_name': 'last_name',
            'fields.first_name': 'first_name',
            'fields.gender': 'gender',
            'fields.phone': 'phone',
            'fields.diet': 'diet',
            'fields.feed_type': 'feed',
            'fields.batch': 'batch',
            'fields.role': 'role_code',
            'fields.comment': 'comment',
            'fields.id': 'nocode_int_id',
            'fields.updated_at': 'last_updated',
            'fields.position': 'occupation',
            'fields.person': 'person_id',
            'fields.photo_attach_id': 'photo',
            'fields.infant': 'child',
            'fields.number': 'number',
            'fields.ticket': 'ticket'
        },
        'transformations': {
            'fields.delete_reason': lambda x, ctx: SKIP_RECORD if isinstance(x,str) and ("FEEDER" in x) else x,
            'fields.person_to_delete': lambda x, ctx: DELETE_RECORD(reason='Person is deleted') if x else None,
            'fields.directions_ref': lambda x, ctx: (
                DELETE_RECORD(reason='Broken directions_ref (AltText or invalid reference)')
                if isinstance(x, str) and x.strip('[]') and any(
                    not part.strip().lstrip('-').isdigit()
                    for part in x.strip('[]').split(',')
                )
                else x
            ),
            'fields.name': lambda x, ctx: x if x and isinstance(x, str) else DELETE_RECORD(reason='Empty name'),
            'fields.diet': lambda x, ctx: x if x else DELETE_RECORD(reason='Empty diet'),
            'fields.feed_type': lambda x, ctx: x if x in FeedType._value2member_map_ else DELETE_RECORD(reason='Empty or invalid feed type'),
            'fields.role': lambda x, ctx: ctx['roles_mapping'].get(x, None).get('code', DELETE_RECORD(reason='Invalid role')) if ctx['roles_mapping'].get(x, None) != None else DELETE_RECORD(reason='Invalid role'),
            'fields.first_name': lambda x, ctx: x if isinstance(x, str) else None,
            'fields.last_name': lambda x, ctx: x if isinstance(x, str) else None,
            'fields.batch': lambda x, ctx: x if isinstance(x, int) else None,
            'fields.updated_at': lambda x, ctx: datetime.now(tz=timezone(timedelta(hours=3))).strftime('%Y-%m-%d %H:%M:%S'),
            'fields.person': lambda x, ctx: x if x != 0 and isinstance(x, int) else None,
            'fields.photo_attach_id': lambda x, ctx: f"{app_config.grist.server}/api/docs/{app_config.grist.doc_id}/attachments/{x}/download" if x else None,
            'fields.infant': lambda x, ctx: bool(x) if x else None,
            'fields.ticket': lambda x, ctx: bool(x) if x else None,
            'fields.gender': lambda x, ctx: x if x in [g.value for g in Gender] and isinstance(x, str) else None,
            'fields.position': lambda x, ctx: x if isinstance(x, str) else None,
            'fields.number': lambda x, ctx: x if isinstance(x, str) else None
        },
        'dependencies': ['Teams']
    },
    {
        'grist_table': 'Arrival_yearly', 
        'insert_query': """
            INSERT INTO arrival (
                id, arrival_date, arrival_transport, 
                departure_date, departure_transport, last_updated,  
                status, badge_id, nocode_int_id, direction_id, role_code
            ) VALUES %s
            ON CONFLICT (nocode_int_id) 
            DO UPDATE SET
                arrival_date = EXCLUDED.arrival_date,
                arrival_transport = EXCLUDED.arrival_transport,
                departure_date = EXCLUDED.departure_date,
                departure_transport = EXCLUDED.departure_transport,
                last_updated = EXCLUDED.last_updated,
                status = EXCLUDED.status,
                badge_id = EXCLUDED.badge_id,
                direction_id = EXCLUDED.direction_id,
                role_code = EXCLUDED.role_code,
                id = EXCLUDED.id
        """,
        'sql_query': "SELECT Arrival_yearly.*, Badge_yearly.name as badge_name, Badge_yearly.role as badge_role, Badge_yearly.diet as badge_diet, Badge_yearly.feed_type as badge_feed_type, Badge_yearly.delete_reason as badge_delete_reson, Badge_yearly.to_delete as badge_to_delete, People.to_delete as person_to_delete FROM Arrival_yearly LEFT JOIN Badge_yearly ON Arrival_yearly.badge=Badge_yearly.id LEFT JOIN People ON Badge_yearly.person=People.id",
        'template': "(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
        'field_mapping': {
            'fields.UUID': 'id',
            'fields.arrival_date': 'arrival_date',
            'fields.arrival_transport': 'arrival_transport',
            'fields.departure_date': 'departure_date',
            'fields.departure_transport': 'departure_transport',
            'fields.updated_at': 'last_updated',
            'fields.status': 'status',
            'fields.badge': 'badge_id',
            'fields.id': 'nocode_int_id',
            'fields.team_ref': 'direction_id',
            'fields.role': 'role_code',
        },
        'transformations': {
            'fields.badge_delete_reson': lambda x, ctx: DELETE_RECORD(reason='Badge marked for delete') if isinstance(x, str) and ("FEEDER" in x) else None,
            'fields.badge_to_delete': lambda x, ctx: DELETE_RECORD(reason='Badge is deleted') if x else None,
            'fields.person_to_delete': lambda x, ctx: DELETE_RECORD(reason='Person linked to badge is deleted') if x else None,
            'fields.delete_reason': lambda x, ctx: SKIP_RECORD if isinstance(x,str) and ("FEEDER" in x) else x,
            'fields.badge': lambda x, ctx: x if isinstance(x, int) and x!= 0 else DELETE_RECORD(reason='Empty or invalid Badge'),
            'fields.badge_name': lambda x, ctx: x if x else DELETE_RECORD(reason='Badge marked for delete'),
            'fields.badge_diet': lambda x, ctx: x if x else DELETE_RECORD(reason='Badge marked for delete'),
            'fields.badge_feed_type': lambda x, ctx: x if x in FeedType._value2member_map_ else DELETE_RECORD(reason='Badge marked for delete'),
            'fields.badge_role': lambda x, ctx: ctx['roles_mapping'].get(x, None).get('code', None) if x!=0 and ctx['roles_mapping'].get(x, None) != None else DELETE_RECORD(reason='Badge marked for delete'),
            'fields.UUID': lambda x, ctx: str(uuid.uuid4()) if not x else x,
            'fields.arrival_date': lambda x, ctx: datetime.fromtimestamp(x).strftime('%Y-%m-%d') if not isinstance(x, dict) and x else DELETE_RECORD(reason='Invalid arrival date'),
            'fields.departure_date': lambda x, ctx: datetime.fromtimestamp(x).strftime('%Y-%m-%d') if not isinstance(x, dict) and x else DELETE_RECORD(reason='Invalid departure date'),
            'fields.updated_at': lambda x, ctx: datetime.now(tz=timezone(timedelta(hours=3))).strftime('%Y-%m-%d %H:%M:%S'),
            'fields.status': lambda x, ctx: ctx['status_mapping'].get(x, None).get('code', DELETE_RECORD(reason='Invalid status')) if ctx['status_mapping'].get(x, None) != None else DELETE_RECORD(reason='Invalid status'),
            'fields.team_ref': lambda x, ctx: x if isinstance(x, int) and x != 0 else None,
            'fields.role': lambda x, ctx: (
                ctx['roles_mapping'].get(x, {}).get('code')
                if isinstance(x, int) and x != 0
                else None
            ),
            'fields.arrival_transport': lambda x, ctx: ctx['arrivals_mapping'].get(x, ctx['arrivals_mapping'].get(1, {})).get('code', None),
            'fields.departure_transport': lambda x, ctx: ctx['arrivals_mapping'].get(x, ctx['arrivals_mapping'].get(1, {})).get('code', None)
        },
        'dependencies': ['Badge_yearly']
    }
]





