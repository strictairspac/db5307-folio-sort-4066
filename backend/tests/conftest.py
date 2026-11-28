import os
import sys
from pathlib import Path

import pytest

# 让测试可以 import src.* 与 scripts.*
BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

os.environ.setdefault('AUTH_KEY', 'test-secret-key')
os.environ.setdefault('CREDENTIAL_TTL_SECONDS', '43200')
os.environ.setdefault('PURGE_INTERVAL_SECONDS', '5')


@pytest.fixture()
def sqlite_engine(monkeypatch):
    """每个测试一份内存 SQLite，并把应用层 engine 指向它。"""
    from sqlalchemy import create_engine
    from sqlalchemy.pool import StaticPool

    from src.config import settings
    from src.models import migrate, tables

    engine = create_engine(
        'sqlite://',
        connect_args={'check_same_thread': False},
        poolclass=StaticPool)

    import sys as _sys
    # 统一替换所有模块在导入时绑定的 engine / cache，保证测试完全走内存 SQLite。
    monkeypatch.setattr(settings, 'engine', engine)
    for module_name, module in list(_sys.modules.items()):
        if module is None:
            continue
        if getattr(module, 'engine', None) is settings.engine:
            monkeypatch.setattr(module, 'engine', engine, raising=False)

    import src.services.workflow as workflow_module
    monkeypatch.setattr(workflow_module, 'engine', engine)

    tables.schema.create_all(engine)
    migrate.upgrade(engine)
    # 再次执行验证幂等。
    migrate.upgrade(engine)
    yield engine
    engine.dispose()


@pytest.fixture()
def users(sqlite_engine):
    from src.constants.workflow import Role
    from src.models.tables import users
    from src.services.security import hash_password
    from src.utils.time import utc_time
    from sqlalchemy import select

    with sqlite_engine.begin() as conn:
        for role in Role:
            conn.execute(users.insert().values(
                username=role.value, role=role.value,
                password_hash=hash_password('pw-123456')))
    with sqlite_engine.connect() as conn:
        return {r: conn.execute(select(users.c.username, users.c.role)
                                .where(users.c.role == r)).first()
                for r in [role.value for role in Role]}


SAMPLE_PAYLOAD = {
    'batch_no': 'WX-20261121-AM', 'run_bytes': 110, 'fan_in': 2,
    'records': [
        {'item_id': 'BX-01', 'accession_no': 'GJ-2026-10', 'title': '江南舆图'},
        {'item_id': 'BX-02', 'accession_no': 'GJ-2026-002', 'title': '海盐县志'},
        {'item_id': 'BX-05', 'accession_no': 'GJ-2025-8', 'title': '山川图考'},
    ],
}


def make_case(engine, payload=None):
    from src.models.tables import cases
    from src.utils.time import utc_time
    import uuid
    with engine.begin() as conn:
        case_id = conn.execute(cases.insert().values(
            slug=uuid.uuid4().hex, title='测试批次', payload=payload or SAMPLE_PAYLOAD,
            author='operator', created_at=utc_time(), lifecycle='active')
        ).inserted_primary_key[0]
    return case_id


def run_to_completion(engine, case_id):
    """同步模拟 worker：领取、求解、收尾，返回 (run_id, evidence_id)。"""
    from src.services import workflow
    from src.services.domain import solve

    job = workflow.claim()
    assert job is not None
    run_id, token, payload = job
    result = solve(payload, engine)
    workflow.finish(run_id, token, result=result)
    with engine.connect() as conn:
        from sqlalchemy import select
        from src.models.tables import evidence, runs
        status = conn.execute(select(runs.c.status).where(runs.c.id == run_id)).scalar_one()
        ev = conn.execute(select(evidence.c.id).where(evidence.c.run_id == run_id)).first()
    return run_id, (ev[0] if ev else None), status
