"""数据库方言辅助。

生产使用 PostgreSQL，依靠 ``FOR UPDATE`` / ``SKIP LOCKED`` 做行级串行化。
本地测试使用 SQLite，不支持这些子句，做透明降级；并发正确性仍由业务状态条件保证。
"""

from sqlalchemy import select

from src.config.settings import engine as default_engine


def _dialect_name(bind):
    # SQLAlchemy 2.0 的 Connection 用 .engine，Engine 自身带 .dialect。
    engine = getattr(bind, 'engine', bind)
    return engine.dialect.name


def supports_row_locking(engine=None):
    dialect = _dialect_name(engine or default_engine)
    return dialect in ('postgresql', 'mysql')


def for_update(statement, skip_locked=False, engine=None):
    if not supports_row_locking(engine):
        return statement
    return statement.with_for_update(skip_locked=skip_locked)


def locked_select(table_or_columns, where_clause=None, engine=None):
    statement = select(table_or_columns)
    if where_clause is not None:
        statement = statement.where(where_clause)
    return for_update(statement, engine=engine)
