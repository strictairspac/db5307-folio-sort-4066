"""幂等结构升级。

初始版本只有启动时的 ``schema.create_all``，不会修改已存在的表。清退与下载凭据
特性需要给 ``business_cases`` 增补生命周期列，并新增 ``download_credentials`` 表。
这里用方言自省做轻量迁移，保证重复执行安全、可在升级中断后再次恢复。
"""

from sqlalchemy import inspect, text

from src.config.settings import IS_MYSQL
from src.models.tables import download_credentials, schema

_CASE_COLUMNS = {
    'lifecycle': "VARCHAR(20) NOT NULL DEFAULT 'active'",
    'withdrawn_at': 'VARCHAR(32)',
    'purge_after': 'VARCHAR(32)',
}


def _add_columns(conn, table_name, columns):
    existing = {column['name'] for column in inspect(conn).get_columns(table_name)}
    for name, ddl_type in columns.items():
        if name in existing:
            continue
        conn.execute(text(f'ALTER TABLE {table_name} ADD COLUMN {name} {ddl_type}'))
    if 'lifecycle' not in existing:
        conn.execute(text(f"UPDATE {table_name} SET lifecycle = 'active' WHERE lifecycle IS NULL"))
        conn.execute(text(f'CREATE INDEX ix_{table_name}_lifecycle ON {table_name} (lifecycle)'))
    if 'purge_after' not in existing:
        conn.execute(text(f'CREATE INDEX ix_{table_name}_purge_after ON {table_name} (purge_after)'))


def upgrade(engine):
    with engine.begin() as conn:
        names = set(inspect(conn).get_table_names())
        if 'business_cases' in names:
            _add_columns(conn, 'business_cases', _CASE_COLUMNS)
        # create_all 只创建缺失的表，已存在的表保持不动。
        schema.create_all(engine, tables=[download_credentials])
        if not IS_MYSQL:
            conn.execute(text(
                'CREATE INDEX IF NOT EXISTS ix_download_credentials_token_hash '
                'ON download_credentials (token_hash)'))
            conn.execute(text(
                'CREATE INDEX IF NOT EXISTS ix_download_credentials_expires_at '
                'ON download_credentials (expires_at)'))
