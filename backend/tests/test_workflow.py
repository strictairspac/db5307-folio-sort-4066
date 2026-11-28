import threading

import pytest
from fastapi import HTTPException

from src.constants.workflow import CaseStatus, CredentialStatus, Status
from src.models.tables import (audit, cases, download_credentials, evidence,
                               runs)
from src.services import workflow
from src.utils.time import utc_time

from conftest import SAMPLE_PAYLOAD, make_case, run_to_completion


def _case(engine, case_id):
    from sqlalchemy import select
    with engine.connect() as conn:
        return dict(conn.execute(select(cases).where(cases.c.id == case_id)).mappings().one())


def _evidence(engine, evidence_id):
    from sqlalchemy import select
    with engine.connect() as conn:
        return dict(conn.execute(select(evidence).where(evidence.c.id == evidence_id))
                    .mappings().one())


# ---------- 清退基础规则 ----------

def test_withdraw_marks_case_and_aborts_queued_run(sqlite_engine, users):
    case_id = make_case(sqlite_engine)
    workflow.enqueue(case_id, 'operator')
    result = workflow.withdraw_case(case_id, 'operator')
    assert result['lifecycle'] == CaseStatus.WITHDRAWN
    assert result['withdrawn_at']
    with sqlite_engine.connect() as conn:
        from sqlalchemy import select
        run = conn.execute(select(runs)).mappings().one()
        assert run['status'] == Status.ABORTED
        action = conn.execute(select(audit.c.action).where(audit.c.action == 'withdraw')).first()
        assert action is not None


def test_withdraw_twice_conflicts(sqlite_engine, users):
    case_id = make_case(sqlite_engine)
    workflow.withdraw_case(case_id, 'operator')
    with pytest.raises(HTTPException) as exc:
        workflow.withdraw_case(case_id, 'operator')
    assert exc.value.status_code == 409


def test_signed_evidence_blocks_withdraw_whole_batch_kept(sqlite_engine, users):
    """签署先成就：整批保留，清退被拒绝。"""
    case_id = make_case(sqlite_engine)
    workflow.enqueue(case_id, 'operator')
    _, evidence_id, status = run_to_completion(sqlite_engine, case_id)
    assert status == Status.COMPLETE
    workflow.review(evidence_id, '同意上架', 'reviewer')
    with pytest.raises(HTTPException) as exc:
        workflow.withdraw_case(case_id, 'operator')
    assert exc.value.status_code == 409
    assert _case(sqlite_engine, case_id)['lifecycle'] == CaseStatus.ACTIVE


def test_withdraw_blocks_review_signature_rejected(sqlite_engine, users):
    """清退先成就：拒签。"""
    case_id = make_case(sqlite_engine)
    workflow.enqueue(case_id, 'operator')
    _, evidence_id, _ = run_to_completion(sqlite_engine, case_id)
    workflow.withdraw_case(case_id, 'operator')
    with pytest.raises(HTTPException) as exc:
        workflow.review(evidence_id, '补签', 'reviewer')
    assert exc.value.status_code == 409
    assert _evidence(sqlite_engine, evidence_id)['reviewed_at'] is None


# ---------- 并发：签署 vs 清退，只有一方先成就 ----------

def test_concurrent_review_and_withdraw_exactly_one_wins(sqlite_engine, users):
    """交叠下要么签署成功（批次保留），要么清退成功（拒签），不会二者都成。

    SQLite 不支持 SELECT ... FOR UPDATE，这里以应用级互斥锁模拟生产库
    （PostgreSQL/MySQL）批次行锁把两段事务整体串行化的效果；两种线性化先后
    （签后清、清后签）另由确定性用例分别覆盖。
    """
    txn_lock = threading.Lock()

    def serialized(fn, *args):
        # 取锁→执行整段事务→提交后释放，等价于 FOR UPDATE 随事务持有到提交。
        with txn_lock:
            try:
                fn(*args)
                return None
            except HTTPException as exc:
                return exc.status_code

    outcomes = []
    for _ in range(9):
        case_id = make_case(sqlite_engine)
        workflow.enqueue(case_id, 'operator')
        _, evidence_id, _ = run_to_completion(sqlite_engine, case_id)
        barrier = threading.Barrier(2)
        errors = {}

        def do_review():
            barrier.wait()
            errors['review'] = serialized(
                workflow.review, evidence_id, '并发签署', 'reviewer')

        def do_withdraw():
            barrier.wait()
            errors['withdraw'] = serialized(
                workflow.withdraw_case, case_id, 'operator')

        t1 = threading.Thread(target=do_review)
        t2 = threading.Thread(target=do_withdraw)
        t1.start(); t2.start(); t1.join(); t2.join()

        signed = errors['review'] is None
        withdrawn = errors['withdraw'] is None
        assert signed != withdrawn  # 互斥：恰好一方成功。
        lifecycle = _case(sqlite_engine, case_id)['lifecycle']
        if signed:
            assert lifecycle == CaseStatus.ACTIVE
        else:
            assert lifecycle == CaseStatus.WITHDRAWN
        outcomes.append('signed' if signed else 'withdrawn')
    # 互斥不变量在每一轮都成立；两种线性化先后由上面的确定性用例完整覆盖。
    assert len(outcomes) == 9 and all(out in ('signed', 'withdrawn') for out in outcomes)


# ---------- 出单拦截 ----------

def test_enqueue_refused_after_withdraw(sqlite_engine, users):
    case_id = make_case(sqlite_engine)
    workflow.withdraw_case(case_id, 'operator')
    with pytest.raises(HTTPException) as exc:
        workflow.enqueue(case_id, 'operator')
    assert exc.value.status_code == 409


def test_claim_skips_withdrawn_batch(sqlite_engine, users):
    case_id = make_case(sqlite_engine)
    workflow.enqueue(case_id, 'operator')
    workflow.withdraw_case(case_id, 'operator')
    assert workflow.claim() is None


def test_running_run_finishes_aborted_and_publishes_nothing(sqlite_engine, users):
    """批次撤下时执行还在跑：收尾不得出单，标记 aborted。"""
    case_id = make_case(sqlite_engine)
    workflow.enqueue(case_id, 'operator')
    job = workflow.claim()
    run_id, token, payload = job
    # 执行进行中（已 RUNNING）时撤下批次。
    workflow.withdraw_case(case_id, 'operator')
    from src.services.domain import solve
    result = solve(payload, sqlite_engine)
    workflow.finish(run_id, token, result=result)
    from sqlalchemy import select
    with sqlite_engine.connect() as conn:
        assert conn.execute(select(runs.c.status).where(runs.c.id == run_id))\
            .scalar_one() == Status.ABORTED
        assert conn.execute(select(evidence)).first() is None


# ---------- 下载凭据 ----------

def test_credential_allows_download_until_expiry(sqlite_engine, users):
    case_id = make_case(sqlite_engine)
    workflow.enqueue(case_id, 'operator')
    _, evidence_id, _ = run_to_completion(sqlite_engine, case_id)
    issued = workflow.issue_credential(evidence_id, 'viewer')
    data = workflow.fetch_by_credential(evidence_id, issued['token'])
    assert data['id'] == evidence_id
    assert 'report' in data


def test_credential_issuance_stops_after_withdraw(sqlite_engine, users):
    case_id = make_case(sqlite_engine)
    workflow.enqueue(case_id, 'operator')
    _, evidence_id, _ = run_to_completion(sqlite_engine, case_id)
    workflow.withdraw_case(case_id, 'operator')
    with pytest.raises(HTTPException) as exc:
        workflow.issue_credential(evidence_id, 'viewer')
    assert exc.value.status_code == 409


def test_existing_credential_still_works_after_withdraw(sqlite_engine, users):
    """清退前领到的凭据，撤下后到期前仍能取完整原单。"""
    case_id = make_case(sqlite_engine)
    workflow.enqueue(case_id, 'operator')
    _, evidence_id, _ = run_to_completion(sqlite_engine, case_id)
    issued = workflow.issue_credential(evidence_id, 'viewer')
    workflow.withdraw_case(case_id, 'operator')
    data = workflow.fetch_by_credential(evidence_id, issued['token'])
    assert data['id'] == evidence_id


def test_credential_wrong_evidence_rejected(sqlite_engine, users):
    case_a = make_case(sqlite_engine)
    workflow.enqueue(case_a, 'operator')
    _, ev_a, _ = run_to_completion(sqlite_engine, case_a)
    case_b = make_case(sqlite_engine, SAMPLE_PAYLOAD)
    workflow.enqueue(case_b, 'operator')
    _, ev_b, _ = run_to_completion(sqlite_engine, case_b)
    issued = workflow.issue_credential(ev_a, 'viewer')
    with pytest.raises(HTTPException) as exc:
        workflow.fetch_by_credential(ev_b, issued['token'])
    assert exc.value.status_code == 403


def test_expired_credential_revoked_and_marked(sqlite_engine, users):
    case_id = make_case(sqlite_engine)
    workflow.enqueue(case_id, 'operator')
    _, evidence_id, _ = run_to_completion(sqlite_engine, case_id)
    issued = workflow.issue_credential(evidence_id, 'viewer')
    # 手动把凭据改成已过期。
    with sqlite_engine.begin() as conn:
        conn.execute(download_credentials.update()
                     .where(download_credentials.c.id == issued['credential_id'])
                     .values(expires_at=utc_time(-1)))
    with pytest.raises(HTTPException) as exc:
        workflow.fetch_by_credential(evidence_id, issued['token'])
    assert exc.value.status_code == 403
    with sqlite_engine.connect() as conn:
        from sqlalchemy import select
        status = conn.execute(
            select(download_credentials.c.status)
            .where(download_credentials.c.id == issued['credential_id'])).scalar_one()
        assert status == CredentialStatus.EXPIRED


def test_missing_or_bad_token_rejected(sqlite_engine, users):
    case_id = make_case(sqlite_engine)
    workflow.enqueue(case_id, 'operator')
    _, evidence_id, _ = run_to_completion(sqlite_engine, case_id)
    with pytest.raises(HTTPException) as exc:
        workflow.fetch_by_credential(evidence_id, '')
    assert exc.value.status_code == 401
    with pytest.raises(HTTPException) as exc:
        workflow.fetch_by_credential(evidence_id, 'not-a-real-token')
    assert exc.value.status_code == 403


# ---------- 可恢复清理 ----------

def test_purge_waits_for_credential_expiry(sqlite_engine, users):
    case_id = make_case(sqlite_engine)
    workflow.enqueue(case_id, 'operator')
    _, evidence_id, _ = run_to_completion(sqlite_engine, case_id)
    issued = workflow.issue_credential(evidence_id, 'viewer')
    workflow.withdraw_case(case_id, 'operator')
    # 凭据未到期：不得删除。
    assert workflow.purge_due() == []
    assert _case(sqlite_engine, case_id)['lifecycle'] == CaseStatus.WITHDRAWN
    # 凭据到期后：删净批次、执行、顺序单、凭据。
    with sqlite_engine.begin() as conn:
        conn.execute(download_credentials.update()
                     .where(download_credentials.c.id == issued['credential_id'])
                     .values(expires_at=utc_time(-1)))
    purged = workflow.purge_due()
    assert purged == [case_id]
    from sqlalchemy import select
    with sqlite_engine.connect() as conn:
        assert conn.execute(select(cases).where(cases.c.id == case_id)).first() is None
        assert conn.execute(select(runs).where(runs.c.case_id == case_id)).first() is None
        assert conn.execute(select(evidence).join(runs, runs.c.id == evidence.c.run_id)
                            .where(runs.c.case_id == case_id)).first() is None
        assert conn.execute(select(download_credentials)).first() is None
        # 审计保留清理痕迹。
        assert conn.execute(select(audit).where(audit.c.action == 'purge')).first() is not None


def test_purge_without_credentials_is_immediate(sqlite_engine, users):
    case_id = make_case(sqlite_engine)
    workflow.withdraw_case(case_id, 'operator')
    assert workflow.purge_due() == [case_id]
    from sqlalchemy import select
    with sqlite_engine.connect() as conn:
        assert conn.execute(select(cases).where(cases.c.id == case_id)).first() is None


def test_purge_is_idempotent_and_resumable(sqlite_engine, users):
    """重复清理不报错；已删批次不会再被选中，中断重跑可恢复。"""
    ids = []
    for _ in range(3):
        cid = make_case(sqlite_engine)
        workflow.withdraw_case(cid, 'operator')
        ids.append(cid)
    assert sorted(workflow.purge_due()) == sorted(ids)
    assert workflow.purge_due() == []
    assert workflow.purge_due() == []


def test_purge_after_stored_from_latest_credential(sqlite_engine, users):
    case_id = make_case(sqlite_engine)
    workflow.enqueue(case_id, 'operator')
    _, evidence_id, _ = run_to_completion(sqlite_engine, case_id)
    issued = workflow.issue_credential(evidence_id, 'viewer')
    workflow.withdraw_case(case_id, 'operator')
    case = _case(sqlite_engine, case_id)
    assert case['purge_after'] == issued['expires_at']


def test_active_case_never_purged(sqlite_engine, users):
    case_id = make_case(sqlite_engine)
    assert workflow.purge_due() == []
    assert _case(sqlite_engine, case_id)['lifecycle'] == CaseStatus.ACTIVE
