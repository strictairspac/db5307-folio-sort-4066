from sqlalchemy import (JSON, Column, ForeignKey, Integer, MetaData, String,
                        Table, Text)

schema = MetaData()
users = Table('accounts', schema,
    Column('id', Integer, primary_key=True),
    Column('username', String(40), nullable=False, unique=True),
    Column('password_hash', String(200), nullable=False),
    Column('role', String(20), nullable=False))
cases = Table('business_cases', schema,
    Column('id', Integer, primary_key=True),
    Column('slug', String(64), nullable=False, unique=True),
    Column('title', String(120), nullable=False),
    Column('payload', JSON, nullable=False),
    Column('author', String(40), nullable=False),
    Column('created_at', String(32), nullable=False),
    # 批次生命周期：active 在案可出单，withdrawn 已清退撤下；到期清理后行被物理删除。
    Column('lifecycle', String(20), nullable=False, server_default='active', index=True),
    Column('withdrawn_at', String(32)),
    # 清理截止时间：所有下载凭据到期之后，批次才可被物理删除。
    Column('purge_after', String(32), index=True))
runs = Table('business_runs', schema,
    Column('id', Integer, primary_key=True),
    Column('case_id', ForeignKey('business_cases.id'), nullable=False, index=True),
    Column('status', String(20), nullable=False, index=True),
    Column('owner', String(40), nullable=False),
    Column('attempt_token', String(36)),
    Column('started_at', String(32)),
    Column('finished_at', String(32)),
    Column('created_at', String(32), nullable=False),
    Column('error', Text))
evidence = Table('business_evidence', schema,
    Column('id', Integer, primary_key=True),
    Column('run_id', ForeignKey('business_runs.id'), nullable=False, unique=True),
    Column('report', JSON, nullable=False),
    Column('digest', String(64), nullable=False),
    Column('reviewer', String(40)),
    Column('review_note', String(500)),
    Column('reviewed_at', String(32)))
# 下载凭据：清退后停发新凭据；已签发凭据在 expires_at 前仍可取完整原单，过期作废。
download_credentials = Table('download_credentials', schema,
    Column('id', Integer, primary_key=True),
    Column('token_hash', String(64), nullable=False, unique=True, index=True),
    Column('evidence_id', ForeignKey('business_evidence.id'), nullable=False, index=True),
    Column('status', String(20), nullable=False, index=True),
    Column('issued_by', String(40), nullable=False),
    Column('issued_at', String(32), nullable=False),
    Column('expires_at', String(32), nullable=False, index=True),
    Column('last_used_at', String(32)))
audit = Table('audit_events', schema,
    Column('id', Integer, primary_key=True),
    Column('actor', String(40), nullable=False),
    Column('action', String(32), nullable=False),
    Column('reference', String(50), nullable=False),
    Column('created_at', String(32), nullable=False))
