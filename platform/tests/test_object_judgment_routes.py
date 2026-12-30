"""P91 5.2절·5.6절: 여섯 종류의 쓰기 라우트는 모두 객체를 판정하거나 판정하지 않는 까닭이 표에 있다.

`test_rbac.py` 의 scope 검사처럼 라우트 표를 통째로 돈다. 쓰기 메서드의 라우트가 `judged` 가 만든
의존(`JUDGED_MARK`)을 어디에도 달지 않았으면 아래 표에 까닭과 함께 있어야 한다. 새 쓰기 라우트를
판정 없이 붙이면 여기서 걸린다. 판정은 종류와 action 을 함께 본다. 턴과 그 앞의 일(`USE_ROUTES`)은
use 이고 나머지는 manage 다 (P91 5.5절). 테스트 DB 가 필요 없다.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from tests.helpers.http import api_routes, make_app, route_key, write_routes
from toolgent.api._owners import JUDGED_MARK

# 경로 접두사 → 그 라우터가 판정하는 종류
KIND_OF_PREFIX = {
    "/agents": "agent",
    "/gateways": "gateway",
    "/mcp-servers": "mcp_server",
    "/backend-apis": "backend_api",
    "/data-services": "data_service",
    "/knowledge-bases": "knowledge_base",
}
CREATE = "만든다. 부른 사람이 소유자가 된다 (P91 5.1절)"
CLONE = "원본은 읽기만 한다. 복제본은 빈 기록과 부른 사람을 소유자로 시작한다 (P91 5.1절)"
OWNER_RULE = "소유자 규칙(소유자와 tenant-admin)이 라우트 안에서 판정한다 (P91 5.3절)"
OWN_SESSION = "자기 대화만 다룬다 (D122)"
NO_OBJECT = "객체가 없다. 저장하지 않는 변환과 검사다"
READ_ONLY = "읽기 scope 의 POST 이고 아무것도 저장하지 않는다 (F0.1 7번)"
MACHINE = "사람이 아니라 인스턴스 토큰이 자격이다 (test_rbac.py 의 machine)"

# 판정 의존 없이 두는 쓰기 라우트와 그 까닭. 표에 없으면 판정해야 한다
NOT_JUDGED: dict[str, str] = {
    # 만들기와 복제
    "POST /agents": CREATE,
    "POST /gateways": CREATE,
    "POST /mcp-servers": CREATE,
    "POST /data-services": CREATE,
    "POST /knowledge-bases": CREATE,
    "POST /backend-apis": "이름이 있으면 이름으로 찾은 뒤 그 프로필의 manage 를 핸들러가 판정한다"
    " (F0.1 5번)",
    "POST /gateways/{gateway_id}/clone": CLONE,
    "POST /mcp-servers/{server_id}/clone": CLONE,
    "POST /agents/{agent_id}/clone": CLONE,
    # 저장하지 않는 POST
    "POST /agents/validate": "검사만 한다. agent_id 를 주어도 정의를 읽기만 한다",
    "POST /backend-apis/verify": NO_OBJECT,
    "POST /backend-apis/convert": NO_OBJECT,
    "POST /backend-apis/{api_id}/versions/{version}/minify": READ_ONLY,
    "POST /mcp-servers/{server_id}/revisions/{n}/preview": READ_ONLY,
    # 소유자와 정책
    **{
        f"PUT {p}/{{{i}}}/{r}": OWNER_RULE
        for p, i in (
            ("/agents", "agent_id"),
            ("/gateways", "gateway_id"),
            ("/mcp-servers", "server_id"),
            ("/backend-apis", "api_id"),
            ("/data-services", "ds_id"),
            ("/knowledge-bases", "kb_id"),
        )
        for r in ("owner", "access")
    },
    # 멈추기
    "POST /agents/{agent_id}/sessions/{session_id}/cancel": "자기 세션의 턴을 멈춘다. 승인자의"
    " 길은 결정과 같은 규칙이다",
    "POST /agents/{agent_id}/runs/{run_id}/cancel": "묶인 사람이나 승인자(agent:approve 와 그"
    " Agent 의 manage)가 멈춘다 (`may_stop`)",
    # 자기 것
    "PATCH /agents/{agent_id}/sessions/{session_id}": OWN_SESSION,
    "DELETE /agents/{agent_id}/sessions/{session_id}": OWN_SESSION,
    "PUT /agents/{agent_id}/sessions/{session_id}/share": OWN_SESSION,
    "DELETE /agents/{agent_id}/sessions/{session_id}/share": OWN_SESSION,
    "PUT /agents/{agent_id}/sessions/{session_id}/turns/{turn_id}/feedback": "자기 세션의 턴에"
    " 매기는 평가다",
    "DELETE /agents/{agent_id}/sessions/{session_id}/turns/{turn_id}/feedback": "자기 세션의"
    " 턴에 매긴 평가를 지운다",
    "POST /agents/{agent_id}/sessions/{session_id}/inspect": "점검은 agent:inspect 를 그대로"
    " 쓴다 (P91 5.5절)",
    "DELETE /agents/{agent_id}/memories/{user_sub}": "자기 기억이나 tenant-admin 이다 (D34)",
    "DELETE /agents/{agent_id}/memories/me/files/{key:path}": "자기 기억이다",
    # 기계
    "POST /agents/{agent_id}/turn-grants/{grant_id}/renew": MACHINE,
    "POST /agents/{agent_id}/turn-grants/{grant_id}/end": MACHINE,
    "POST /agents/{agent_id}/sandboxes": MACHINE,
    "POST /agents/{agent_id}/sandboxes/touch": MACHINE,
    "POST /agents/{agent_id}/sandboxes/close": MACHINE,
}
# 턴과 그 앞의 일. 그 Agent 와 대화할 수 있는 사람(use)이 부른다 (P91 5.5절). 깨우기는 홈 채팅이
# 턴 앞에 부르고, 첨부는 턴에 붙는다. 이 밖의 판정은 모두 manage 다
USE_ROUTES = {
    "POST /agents/{agent_id}/chat",
    "POST /agents/{agent_id}/sessions/{session_id}/decisions",
    "POST /agents/{agent_id}/sessions/{session_id}/regenerate",
    "POST /agents/{agent_id}/wake",
    "POST /agents/{agent_id}/uploads",
    "DELETE /agents/{agent_id}/uploads/{upload_id}",
}


def _marks(dependant: Any) -> Iterator[tuple[str, str]]:
    """의존 나무 어디에든 달린 판정 표시 (종류, action). 라우트 의존과 인자 의존을 함께 본다."""
    for d in dependant.dependencies:
        mark = getattr(d.call, JUDGED_MARK, None)
        if mark is not None:
            yield mark
        yield from _marks(d)


def _kind(path: str) -> str | None:
    return next(
        (k for p, k in KIND_OF_PREFIX.items() if path == p or path.startswith(p + "/")), None
    )


def test_every_write_route_of_the_six_kinds_is_judged_or_listed(
    offline_settings, fake_clusters, fake_secrets
):
    """판정이 없고 표에도 없는 쓰기 라우트가 없다. 판정한 라우트는 그 접두사의 종류를 판정하고,
    action 은 `USE_ROUTES` 면 use, 아니면 manage 다. 표의 항목은 실제 라우트이고 판정 의존이
    없다."""
    app = make_app(offline_settings, fake_clusters, fake_secrets)
    writes = {route_key(r): r for r in write_routes(app) if _kind(r.path) is not None}
    # 빈 표를 도는 검사는 있으나 마나다 (F0.1 의 쓰기 라우트는 129개다)
    assert len(writes) > 120, f"여섯 종류의 쓰기 라우트를 {len(writes)}개만 찾았다"

    missing, wrong, stale = [], [], []
    for key, route in sorted(writes.items()):
        marks = set(_marks(route.dependant))
        if not marks:
            if key not in NOT_JUDGED:
                missing.append(key)
            continue
        action = "use" if key in USE_ROUTES else "manage"
        if marks != {(_kind(route.path), action)}:
            wrong.append(f"{key} {sorted(marks)}")
        if key in NOT_JUDGED:
            stale.append(key)
    assert missing == [], "판정 의존(judged)을 달거나 NOT_JUDGED 에 까닭을 적는다"
    assert wrong == [], "그 접두사의 종류를 USE_ROUTES 면 use, 아니면 manage 로 판정한다"
    assert stale == [], "판정하게 된 라우트는 NOT_JUDGED 에서 뺀다"
    assert sorted(set(NOT_JUDGED) - set(writes)) == [], "없는 라우트가 표에 있다"
    assert sorted(USE_ROUTES - set(writes)) == [], "없는 라우트가 USE_ROUTES 에 있다"
    assert sorted(USE_ROUTES & set(NOT_JUDGED)) == [], "use 라우트는 판정 없이 둘 수 없다"


def test_preview_routes_judge_manage_of_the_source(offline_settings, fake_clusters, fake_secrets):
    """미리 보기 라우트는 읽기까지 모두 원본 Agent 의 manage 를 판정한다 (P91 5.5절). 경로의
    agent_id 가 원본이다."""
    app = make_app(offline_settings, fake_clusters, fake_secrets)
    previews = [
        r for r in api_routes(app.routes) if r.path.startswith("/agents/{agent_id}/preview")
    ]
    assert len(previews) > 10
    for route in previews:
        assert ("agent", "manage") in set(_marks(route.dependant)), route_key(route)
