import pytest
from fastapi.testclient import TestClient

from src.main import app
from src.services.security import current_user

from conftest import SAMPLE_PAYLOAD, make_case


def _auth(role):
    return {'sub': role, 'role': role, 'exp': 9_999_999_999}


@pytest.fixture()
def client(sqlite_engine, monkeypatch):
    # 表结构由 sqlite_engine 夹具建好；关闭 lifespan，避免启动时连真实 Postgres/Redis。
    class _FakeRedis:
        def ping(self):
            return True

        def lpush(self, *a):
            return 1

        def ltrim(self, *a):
            return True

    import src.routes.workflow as routes_module
    monkeypatch.setattr(routes_module, 'cache', _FakeRedis())
    app.dependency_overrides[current_user] = lambda: _auth('operator')
    # 不使用 with，避免触发应用 lifespan（其中会连真实 Postgres/Redis）。
    test_client = TestClient(app)
    from src.models.tables import schema
    schema.create_all(sqlite_engine)
    yield test_client
    app.dependency_overrides.clear()


def _create_case_with_run(client):
    case = client.post('/cases', json={'title': '批次A', 'payload': SAMPLE_PAYLOAD}).json()
    client.post(f"/cases/{case['id']}/runs")
    return case['id']


def _complete_run(engine, case_id):
    from conftest import run_to_completion
    return run_to_completion(engine, case_id)


def test_unauthenticated_request_rejected(sqlite_engine):
    # 鉴权在路由处理前生效，无需触发 lifespan。
    tc = TestClient(app)
    assert tc.get('/cases').status_code == 401


def test_full_sign_keeps_batch_and_blocks_withdraw(client, sqlite_engine):
    case_id = _create_case_with_run(client)
    _, evidence_id, status = _complete_run(sqlite_engine, case_id)
    assert status == 'complete'
    # 复核员签署。
    app.dependency_overrides[current_user] = lambda: _auth('reviewer')
    review = client.post(f'/evidence/{evidence_id}/review', json={'note': '同意'})
    assert review.status_code == 200
    # 编目员随后清退被拒，整批保留。
    app.dependency_overrides[current_user] = lambda: _auth('operator')
    conflict = client.post(f'/cases/{case_id}/withdraw')
    assert conflict.status_code == 409
    assert client.get('/cases').json()[0]['lifecycle'] == 'active'


def test_withdraw_rejects_review_and_stops_new_credentials(client, sqlite_engine):
    case_id = _create_case_with_run(client)
    _, evidence_id, _ = _complete_run(sqlite_engine, case_id)
    # 清退先成就。
    withdrawn = client.post(f'/cases/{case_id}/withdraw')
    assert withdrawn.status_code == 200
    assert withdrawn.json()['lifecycle'] == 'withdrawn'
    # 拒签。
    app.dependency_overrides[current_user] = lambda: _auth('reviewer')
    assert client.post(f'/evidence/{evidence_id}/review',
                       json={'note': '补签'}).status_code == 409
    # 停发新凭据。
    assert client.post(f'/evidence/{evidence_id}/credentials').status_code == 409
    # 撤下后不得再发起执行（切回编目员，命中业务冲突而非权限）。
    app.dependency_overrides[current_user] = lambda: _auth('operator')
    assert client.post(f'/cases/{case_id}/runs').status_code == 409


def test_credential_download_flow_and_expiry(client, sqlite_engine):
    case_id = _create_case_with_run(client)
    _, evidence_id, _ = _complete_run(sqlite_engine, case_id)
    issued = client.post(f'/evidence/{evidence_id}/credentials').json()
    token = issued['token']
    # 凭凭据可取完整原单。
    ok = client.get(f'/downloads/evidence/{evidence_id}', params={'token': token})
    assert ok.status_code == 200
    assert ok.json()['id'] == evidence_id
    assert 'report' in ok.json()
    # 无凭据 / 错误凭据被拒。
    assert client.get(f'/downloads/evidence/{evidence_id}').status_code == 401
    assert client.get(f'/downloads/evidence/{evidence_id}',
                      params={'token': 'bad'}).status_code == 403
    # 凭据过期后作废。
    from src.models.tables import download_credentials
    from src.utils.time import utc_time
    with sqlite_engine.begin() as conn:
        conn.execute(download_credentials.update()
                     .where(download_credentials.c.id == issued['credential_id'])
                     .values(expires_at=utc_time(-1)))
    expired = client.get(f'/downloads/evidence/{evidence_id}', params={'token': token})
    assert expired.status_code == 403


def test_credential_survives_withdraw_until_expiry(client, sqlite_engine):
    case_id = _create_case_with_run(client)
    _, evidence_id, _ = _complete_run(sqlite_engine, case_id)
    issued = client.post(f'/evidence/{evidence_id}/credentials').json()
    client.post(f'/cases/{case_id}/withdraw')
    # 清退前领取的凭据，撤下后到期前仍能取完整原单。
    ok = client.get(f'/downloads/evidence/{evidence_id}',
                    params={'token': issued['token']})
    assert ok.status_code == 200


def test_viewer_cannot_withdraw_or_review(client, sqlite_engine):
    case_id = _create_case_with_run(client)
    _, evidence_id, _ = _complete_run(sqlite_engine, case_id)
    app.dependency_overrides[current_user] = lambda: _auth('viewer')
    assert client.post(f'/cases/{case_id}/withdraw').status_code == 403
    assert client.post(f'/evidence/{evidence_id}/review',
                       json={'note': 'x'}).status_code == 403
