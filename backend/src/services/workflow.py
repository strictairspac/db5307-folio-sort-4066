import hashlib
import logging
import secrets
import uuid

from fastapi import HTTPException
from sqlalchemy import and_, or_, select

from src.config.settings import CREDENTIAL_TTL_SECONDS, engine
from src.constants.workflow import CaseStatus, CredentialStatus, Status
from src.models.tables import (audit, cases, download_credentials, evidence,
                               runs)
from src.services import domain
from src.utils.db import for_update
from src.utils.encoding import canonical
from src.utils.time import utc_time


def log(conn, actor, action, reference):
    conn.execute(audit.insert().values(actor=actor, action=action, reference=str(reference),
                                       created_at=utc_time()))


def recent(table):
    with engine.connect() as conn:
        return [dict(row) for row in
                conn.execute(select(table).order_by(table.c.id.desc()).limit(100)).mappings()]


def found(conn, table, identity):
    row = conn.execute(select(table).where(table.c.id == identity)).mappings().first()
    if row is None:
        raise HTTPException(404, '找不到该记录')
    return dict(row)


def make_case(title, payload, actor):
    title = title.strip()
    if not title:
        raise HTTPException(422, '档案名称不能为空')
    try:
        if len(canonical(payload)) > 512 * 1024:
            raise ValueError('业务输入超过 512 KiB')
        if callable(getattr(domain, 'validate', None)):
            domain.validate(payload)
    except (ValueError, TypeError) as exc:
        raise HTTPException(422, str(exc)) from None
    with engine.begin() as conn:
        case_id = conn.execute(cases.insert().values(
            slug=uuid.uuid4().hex, title=title, payload=payload, author=actor,
            created_at=utc_time(), lifecycle=CaseStatus.ACTIVE)).inserted_primary_key[0]
        log(conn, actor, 'create_case', case_id)
        return found(conn, cases, case_id)


def enqueue(case_id, actor):
    with engine.begin() as conn:
        case = found(conn, cases, case_id)
        # 批次一撤下即不得再出单，排队入口直接拒绝。
        if case['lifecycle'] != CaseStatus.ACTIVE:
            raise HTTPException(409, '该批次已清退撤下，不能再发起执行')
        run_id = conn.execute(runs.insert().values(case_id=case_id, status=Status.QUEUED,
                              owner=actor, created_at=utc_time())).inserted_primary_key[0]
        log(conn, actor, 'enqueue', run_id)
        result = found(conn, runs, run_id)
    _wake_worker()
    return result


def _wake_worker():
    try:
        from src.config.settings import cache
        cache.lpush('worker:wake', 'queued')
        cache.ltrim('worker:wake', 0, 99)
    except Exception:
        # The durable database queue is polled even if Redis is temporarily unavailable.
        pass


def _locked_case(conn, case_id):
    """锁定批次行，把签署与清退串行化，保证只有一方先成就。"""
    statement = for_update(select(cases).where(cases.c.id == case_id),
                           engine=conn)
    row = conn.execute(statement).mappings().first()
    if row is None:
        raise HTTPException(404, '找不到该批次')
    return dict(row)


def claim():
    ready = or_(runs.c.status == Status.QUEUED,
                and_(runs.c.status == Status.RUNNING, runs.c.started_at < utc_time(-600)))
    with engine.begin() as conn:
        # 只领取在案批次的执行；撤下批次即使仍有排队/回收任务也不会再被调度出单。
        candidate = conn.execute(
            for_update(
                select(runs.c.id, runs.c.case_id).where(ready)
                .join(cases, cases.c.id == runs.c.case_id)
                .where(cases.c.lifecycle == CaseStatus.ACTIVE)
                .order_by(runs.c.id).limit(1),
                skip_locked=True, engine=conn)
        ).first()
        if not candidate:
            return None
        token = str(uuid.uuid4())
        conn.execute(runs.update().where(runs.c.id == candidate.id).values(
            started_at=utc_time(), status=Status.RUNNING, attempt_token=token))
        return candidate.id, token, found(conn, cases, candidate.case_id)['payload']


def finish(run_id, token, result=None, error=None):
    """执行收尾。撤下批次的执行即使跑完也不得发布顺序单，统一转为 aborted。"""
    digest = hashlib.sha256(canonical(result)).hexdigest() if result is not None else None
    with engine.begin() as conn:
        run = conn.execute(select(runs).where(runs.c.id == run_id)).mappings().first()
        if run is None or run['attempt_token'] != token or run['status'] != Status.RUNNING:
            return
        # 与清退/签署竞争同一把批次行锁；READ COMMITTED 下 FOR UPDATE 会读到清退已提交的
        # 最新生命周期，保证清退先提交时本执行不再出单。
        case = conn.execute(
            for_update(select(cases).where(cases.c.id == run['case_id']), engine=conn)
        ).mappings().first()
        withdrawn = case is not None and case['lifecycle'] != CaseStatus.ACTIVE
        if withdrawn:
            count = conn.execute(runs.update().where(
                runs.c.id == run_id, runs.c.attempt_token == token,
                runs.c.status == Status.RUNNING).values(
                status=Status.ABORTED, finished_at=utc_time(),
                error='批次已清退撤下，执行结果不予发布')).rowcount
            if count:
                log(conn, 'worker', 'aborted', run_id)
            return
        status = Status.FAILED if error else Status.COMPLETE
        count = conn.execute(runs.update().where(
            runs.c.id == run_id, runs.c.attempt_token == token,
            runs.c.status == Status.RUNNING).values(
            status=status, finished_at=utc_time(), error=error)).rowcount
        if not count:
            return
        if result is not None:
            conn.execute(evidence.insert().values(run_id=run_id, report=result, digest=digest))
        log(conn, 'worker', status.value, run_id)


def review(identity, note, actor):
    """复核签署。与清退互斥：批次已撤下则拒签。"""
    note = note.strip()
    if not note:
        raise HTTPException(422, '复核意见不能为空')
    with engine.begin() as conn:
        evidence_row = found(conn, evidence, identity)
        case = _locked_case_by_evidence(conn, evidence_row['run_id'])
        if case['lifecycle'] != CaseStatus.ACTIVE:
            raise HTTPException(409, '该批次已清退撤下，拒绝签署')
        count = conn.execute(
            evidence.update().where(evidence.c.id == identity, evidence.c.reviewed_at.is_(None))
            .values(review_note=note, reviewer=actor, reviewed_at=utc_time())).rowcount
        if count != 1:
            raise HTTPException(409, '该证据已经复核')
        log(conn, actor, 'review', identity)
        return found(conn, evidence, identity)


def _locked_case_by_evidence(conn, run_id):
    run = conn.execute(select(runs.c.case_id).where(runs.c.id == run_id)).mappings().first()
    if run is None:
        raise HTTPException(404, '找不到该执行')
    return _locked_case(conn, run['case_id'])


def withdraw_case(case_id, actor):
    """编目员清退整批。签署先成就则保留整批并拒绝清退；清退先成就则拒签并撤下整批。"""
    with engine.begin() as conn:
        case = _locked_case(conn, case_id)
        if case['lifecycle'] == CaseStatus.WITHDRAWN:
            raise HTTPException(409, '该批次已清退撤下')
        signed = conn.execute(
            select(evidence.c.id).join(runs, runs.c.id == evidence.c.run_id)
            .where(runs.c.case_id == case_id, evidence.c.reviewed_at.is_not(None)).limit(1)
        ).first()
        if signed:
            # 签署先成就：整批保留，清退被拒绝。
            raise HTTPException(409, '该批次已有复核签署，整批保留，不能清退')
        purge_after = _latest_credential_expiry(conn, case_id)
        conn.execute(cases.update().where(cases.c.id == case_id).values(
            lifecycle=CaseStatus.WITHDRAWN, withdrawn_at=utc_time(), purge_after=purge_after))
        # 撤下在途执行：已在跑的不强制中断，但收尾时一律拦截出单并标记 aborted。
        conn.execute(runs.update().where(
            runs.c.case_id == case_id, runs.c.status.in_((Status.QUEUED, Status.RUNNING)))
            .values(status=Status.ABORTED, finished_at=utc_time(),
                    error='批次清退撤下，执行终止且不发布顺序单'))
        log(conn, actor, 'withdraw', case_id)
        return found(conn, cases, case_id)


def _latest_credential_expiry(conn, case_id):
    """撤下批次当前凭据的最晚到期时间；无凭据则立即可清理。"""
    row = conn.execute(
        select(download_credentials.c.expires_at).join(
            evidence, evidence.c.id == download_credentials.c.evidence_id)
        .join(runs, runs.c.id == evidence.c.run_id)
        .where(runs.c.case_id == case_id,
               download_credentials.c.status == CredentialStatus.ISSUED)
        .order_by(download_credentials.c.expires_at.desc()).limit(1)).first()
    return row[0] if row else utc_time()


def issue_credential(identity, actor):
    """申领下载凭据。清退后停发；仅在案批次可签发。"""
    with engine.begin() as conn:
        evidence_row = found(conn, evidence, identity)
        case = _locked_case_by_evidence(conn, evidence_row['run_id'])
        if case['lifecycle'] != CaseStatus.ACTIVE:
            raise HTTPException(409, '该批次已清退撤下，停发下载凭据')
        token = secrets.token_urlsafe(32)
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        expires_at = utc_time(CREDENTIAL_TTL_SECONDS)
        credential_id = conn.execute(download_credentials.insert().values(
            token_hash=token_hash, evidence_id=identity, status=CredentialStatus.ISSUED,
            issued_by=actor, issued_at=utc_time(), expires_at=expires_at,
            last_used_at=None)).inserted_primary_key[0]
        log(conn, actor, 'issue_credential', credential_id)
        return {'credential_id': credential_id, 'token': token,
                'evidence_id': identity, 'expires_at': expires_at,
                'download_path': f'/downloads/evidence/{identity}?token={token}'}


def fetch_by_credential(identity, token):
    """凭下载凭据取完整原单。凭据须有效、归属匹配且未过期，过期即作废。"""
    if not token:
        raise HTTPException(401, '缺少下载凭据')
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    with engine.begin() as conn:
        credential = conn.execute(
            select(download_credentials).where(
                download_credentials.c.token_hash == token_hash)).mappings().first()
        if credential is None or credential['evidence_id'] != identity:
            raise HTTPException(403, '下载凭据无效或与该顺序单不匹配')
        expired = (credential['status'] != CredentialStatus.ISSUED
                   or credential['expires_at'] < utc_time())
        if expired:
            if credential['status'] == CredentialStatus.ISSUED:
                # 独立标记并随本事务提交，避免随后抛错把状态更新回滚。
                conn.execute(download_credentials.update()
                             .where(download_credentials.c.id == credential['id'])
                             .values(status=CredentialStatus.EXPIRED))
            forbidden = '下载凭据已过期作废'
        else:
            forbidden = None
            evidence_row = found(conn, evidence, identity)
            conn.execute(download_credentials.update()
                         .where(download_credentials.c.id == credential['id'])
                         .values(last_used_at=utc_time()))
            result = dict(evidence_row)
    if forbidden:
        raise HTTPException(403, forbidden)
    return result


def expire_credentials(conn=None):
    """把到期仍处于 issued 的凭据标记为 expired，返回受影响行数。"""
    if conn is not None:
        return conn.execute(
            download_credentials.update().where(
                download_credentials.c.status == CredentialStatus.ISSUED,
                download_credentials.c.expires_at < utc_time())
            .values(status=CredentialStatus.EXPIRED)).rowcount
    with engine.begin() as own_conn:
        return expire_credentials(own_conn)


def _purgeable_case_ids(conn):
    """撤下且不存在任何未到期下载凭据的批次。

    权威条件是"没有仍有效的凭据"，而非存储的 purge_after 快照；后者只作展示与索引。
    这样即使凭据到期时间被修正，也以凭据表的真实状态为准。
    """
    now = utc_time()
    rows = conn.execute(
        select(cases.c.id).where(cases.c.lifecycle == CaseStatus.WITHDRAWN)).all()
    purgeable = []
    for (case_id,) in rows:
        open_credential = conn.execute(
            select(download_credentials.c.id).join(
                evidence, evidence.c.id == download_credentials.c.evidence_id)
            .join(runs, runs.c.id == evidence.c.run_id)
            .where(runs.c.case_id == case_id,
                   download_credentials.c.status == CredentialStatus.ISSUED,
                   download_credentials.c.expires_at > now).limit(1)).first()
        if open_credential is None:
            purgeable.append(case_id)
    return purgeable


def purge_due():
    """清理已到删除时点的撤下批次。

    每个批次独立事务、按外键逆序删除（凭据→顺序单→执行→批次）。中断后重跑只会
    处理仍满足条件的批次，天然可恢复、可重试。
    """
    with engine.begin() as conn:
        expire_credentials(conn)
        case_ids = _purgeable_case_ids(conn)
    purged = []
    for case_id in case_ids:
        try:
            with engine.begin() as conn:
                locked = conn.execute(
                    for_update(
                        select(cases.c.id).where(
                            cases.c.id == case_id,
                            cases.c.lifecycle == CaseStatus.WITHDRAWN),
                        skip_locked=True, engine=conn)
                ).first()
                if locked is None:
                    continue
                run_ids = [row[0] for row in conn.execute(
                    select(runs.c.id).where(runs.c.case_id == case_id)).all()]
                evidence_ids = [row[0] for row in conn.execute(
                    select(evidence.c.id).where(evidence.c.run_id.in_(run_ids))).all()] \
                    if run_ids else []
                if evidence_ids:
                    conn.execute(download_credentials.delete().where(
                        download_credentials.c.evidence_id.in_(evidence_ids)))
                    conn.execute(evidence.delete().where(evidence.c.id.in_(evidence_ids)))
                if run_ids:
                    conn.execute(runs.delete().where(runs.c.id.in_(run_ids)))
                # 凭据全部到期后删净撤下的批次；清理动作仍留在审计事件中。
                conn.execute(cases.delete().where(cases.c.id == case_id))
                log(conn, 'cleaner', 'purge', case_id)
                purged.append(case_id)
        except Exception:
            # 单个批次清理失败不影响其他批次；下轮扫描自动重试，保证可恢复。
            logging.exception('Purge failed for case %s', case_id)
    return purged
