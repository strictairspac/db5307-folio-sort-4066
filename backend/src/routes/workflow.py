from fastapi import APIRouter, Depends, Query
from sqlalchemy import text

from src.config.settings import cache, engine
from src.controllers.workflow import download_with_credential
from src.models.tables import audit, cases, download_credentials, evidence, runs
from src.schemas.workflow import CaseForm, LoginForm, ReviewForm
from src.services import domain, workflow
from src.services.security import current_user, login, operator, reviewer

router = APIRouter()


@router.get('/health')
def health():
    with engine.connect() as conn:
        conn.execute(text('SELECT 1')).scalar_one()
    cache.ping()
    return {'ok': True}


@router.post('/login')
def sign_in(form: LoginForm):
    return login(form.username, form.password)


@router.get('/spec')
def spec(_=Depends(current_user)):
    return domain.SPEC


@router.get('/cases')
def list_cases(_=Depends(current_user)):
    return workflow.recent(cases)


@router.post('/cases', status_code=201)
def create_case(form: CaseForm, actor=Depends(operator)):
    return workflow.make_case(form.title, form.payload, actor)


@router.post('/cases/{case_id}/withdraw', status_code=200)
def withdraw(case_id: int, actor=Depends(operator)):
    return workflow.withdraw_case(case_id, actor)


@router.get('/runs')
def list_runs(_=Depends(current_user)):
    return workflow.recent(runs)


@router.post('/cases/{case_id}/runs', status_code=202)
def start_run(case_id: int, actor=Depends(operator)):
    return workflow.enqueue(case_id, actor)


@router.get('/evidence')
def list_evidence(_=Depends(current_user)):
    return workflow.recent(evidence)


@router.post('/evidence/{identity}/credentials', status_code=201)
def create_credential(identity: int, actor=Depends(current_user)):
    # 任意在案用户可申领；清退后由服务层停发。
    return workflow.issue_credential(identity, actor['sub'])


@router.get('/downloads/evidence/{identity}')
def download_evidence(identity: int, token: str = Query(default='')):
    # 公开取单通道，仅靠下载凭据鉴权；凭据过期即作废。
    return download_with_credential(identity, token)


@router.post('/evidence/{identity}/review')
def review_evidence(identity: int, form: ReviewForm, actor=Depends(reviewer)):
    return workflow.review(identity, form.note, actor)


@router.get('/credentials')
def list_credentials(_=Depends(current_user)):
    return workflow.recent(download_credentials)


@router.get('/audit')
def list_audit(_=Depends(current_user)):
    return workflow.recent(audit)
