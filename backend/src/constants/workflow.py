from enum import StrEnum


class Role(StrEnum):
    OPERATOR = 'operator'
    REVIEWER = 'reviewer'
    VIEWER = 'viewer'


class Status(StrEnum):
    QUEUED = 'queued'
    RUNNING = 'running'
    COMPLETE = 'complete'
    FAILED = 'failed'
    ABORTED = 'aborted'


class CaseStatus(StrEnum):
    ACTIVE = 'active'
    WITHDRAWN = 'withdrawn'


class CredentialStatus(StrEnum):
    ISSUED = 'issued'
    EXPIRED = 'expired'
