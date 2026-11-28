from starlette.responses import Response

from src.services.workflow import fetch_by_credential
from src.utils.encoding import canonical


def download_with_credential(identity, token):
    # 凭据自校验归属与有效期；通过后返回完整原单。
    data = fetch_by_credential(identity, token)
    return Response(canonical(data), media_type='application/json', headers={
        'Content-Disposition': f'attachment; filename="evidence-{identity}.json"'})
