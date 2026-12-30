"""P91 5.2절·5.6절: 여섯 종류의 쓰기는 객체의 manage 를 판정한다.

규칙은 Database 하나로 자세히 보고, 여섯 종류와 Agent 의 곁 라우터는 판정이 붙었는지를 본다.
판정은 본문 검사보다 먼저라서 틀린 본문(`[]`)을 보내면 판정을 지난 사람은 422, 막힌 사람은 403
이다. 아무것도 바꾸지 않고 판정만 본다. 테스트 Mongo 가 있어야 한다. header 모드의 요청 주체는
platform-admin `header` 다.
"""

from __future__ import annotations

from typing import Any

import pytest

from tests.helpers.auth import as_principal
from tests.helpers.backend_apis import upload_backend
from tests.helpers.owners import ONLY_ALICE, members, owned_database, refused, six_kinds
from toolgent.auth import rbac

NO_BODY = object()


def _send(client, method: str, path: str, body: Any = NO_BODY):
    if body is NO_BODY:
        return client.request(method, path)
    return client.request(method, path, json=body)


@pytest.fixture
def objects(client, fake_clusters, mongo, fake_pg) -> dict[str, tuple[str, str, str]]:
    return six_kinds(client, fake_clusters, mongo)


# -- 규칙 (Database) ---------------------------------------------------------------------------


def test_manage_rule_on_a_database(client, mongo):
    """빈 목록은 오늘의 role 규칙(developer 이상)이다. 목록이 있으면 소유자, tenant-admin,
    platform-admin 과 목록에 맞는 사람만 쓴다. 응답의 `permissions.manage` 가 같은 판정이다."""
    url = owned_database(client, mongo)
    members(mongo, {"dave": rbac.DEVELOPER})
    with as_principal(client, "carol", rbac.DEVELOPER):
        r = client.patch(url, json={"display_name": "by carol"})
        assert r.status_code == 200, r.text
        assert r.json()["permissions"]["manage"] is True
    assert client.put(f"{url}/access", json={"manage": {"people": ["dave"]}}).status_code == 200
    with as_principal(client, "carol", rbac.DEVELOPER):
        assert client.get(url).json()["permissions"]["manage"] is False
        r = client.patch(url, json={"display_name": "carol again"})
        assert r.status_code == 403 and r.json()["detail"] == {
            "code": "forbidden",
            "detail": "you may not manage this resource",
            "action": "manage",
        }
        assert refused(client.delete(url))
    for sub, role in (
        ("dave", rbac.DEVELOPER),
        ("alice", rbac.DEVELOPER),
        ("ta", rbac.TENANT_ADMIN),
    ):
        with as_principal(client, sub, role):
            r = client.patch(url, json={"display_name": f"by {sub}"})
            assert r.status_code == 200, (sub, r.text)
            assert r.json()["permissions"]["manage"] is True
    assert client.patch(url, json={"display_name": "by header"}).status_code == 200
    # role 목록: tenant-admin 만 고르면 developer 는 소유자가 아니면 못 쓴다
    r = client.put(f"{url}/access", json={"manage": {"roles": [rbac.TENANT_ADMIN]}})
    assert r.status_code == 200, r.text
    with as_principal(client, "dave", rbac.DEVELOPER):
        assert refused(client.patch(url, json={"display_name": "dave again"}))
    with as_principal(client, "alice", rbac.DEVELOPER):
        assert client.patch(url, json={"display_name": "alice again"}).status_code == 200
    # 목록을 비우면 다시 role 규칙이다
    assert client.put(f"{url}/access", json={}).status_code == 200
    with as_principal(client, "carol", rbac.DEVELOPER):
        assert client.patch(url, json={"display_name": "carol last"}).status_code == 200


# -- 여섯 종류와 Agent 의 곁 라우터 --------------------------------------------------------------

# 종류 → 판정을 보는 쓰기 (메서드, 경로 꼬리, 본문, 판정을 지난 사람의 상태). 본문이 틀려도
# 판정이 먼저다
PROBES: dict[str, list[tuple[str, str, Any, int]]] = {
    "agent": [
        ("PUT", "", [], 422),
        ("PUT", "/overrides", [], 422),
        ("POST", "/evaluation-sets", [], 422),
        ("PUT", "/evaluation-gate", [], 422),
        ("POST", "/llm-token/rotate", [], 422),
    ],
    "gateway": [("PUT", "", [], 422), ("PATCH", "", [], 422), ("PUT", "/overrides", [], 422)],
    "mcp_server": [("PUT", "", [], 422), ("PATCH", "", [], 422), ("POST", "/publish", [], 422)],
    "backend_api": [("PATCH", "", [], 422), ("DELETE", "/tokens/nope", NO_BODY, 404)],
    "data_service": [("PATCH", "", [], 422)],
    "knowledge_base": [("PATCH", "", [], 422), ("POST", "/documents/url", [], 422)],
}


@pytest.mark.parametrize("kind", list(PROBES))
def test_writes_judge_manage_on_each_kind(client, objects, kind):
    """편집 목록 밖의 developer 는 403 `forbidden`(action manage)이고, 목록의 사람은 판정을
    지나 본문 검사(422)나 없는 대상(404)에 닿는다."""
    prefix, object_id, _coll = objects[kind]
    url = f"{prefix}/{object_id}"
    assert client.put(f"{url}/access", json=ONLY_ALICE).status_code == 200
    for method, tail, body, passed in PROBES[kind]:
        with as_principal(client, "dave", rbac.DEVELOPER):
            r = _send(client, method, url + tail, body)
            assert refused(r), (method, tail, r.status_code, r.text)
        with as_principal(client, "alice", rbac.DEVELOPER):
            r = _send(client, method, url + tail, body)
            assert r.status_code == passed, (method, tail, r.status_code, r.text)
    with as_principal(client, "dave", rbac.DEVELOPER):
        assert client.get(url).json()["permissions"]["manage"] is False
        assert refused(client.delete(url))


def test_preview_judges_manage_of_the_source(client, objects):
    """미리 보기는 읽기까지 원본의 manage 다. 목록 밖의 developer 는 자기 미리 보기도 못 본다."""
    _p, agent_id, _c = objects["agent"]
    url = f"/agents/{agent_id}"
    assert client.put(f"{url}/access", json=ONLY_ALICE).status_code == 200
    with as_principal(client, "dave", rbac.DEVELOPER):
        for method, tail in (("GET", "/preview"), ("GET", "/previews"), ("DELETE", "/preview")):
            assert refused(client.request(method, url + tail)), tail
    with as_principal(client, "alice", rbac.DEVELOPER):
        r = client.get(f"{url}/preview")
        assert r.status_code == 404 and r.json()["detail"]["code"] == "preview_not_found"
        assert client.get(f"{url}/previews").json() == {"previews": []}


def test_backend_api_upload_judges_the_existing_profile(client, objects):
    """이름이 있으면 새 버전이라 그 프로필의 manage 다. 새 이름은 만들기라 판정하지 않는다."""
    _p, bp_id, _c = objects["backend_api"]
    name = client.get(f"/backend-apis/{bp_id}").json()["name"]
    assert client.put(f"/backend-apis/{bp_id}/access", json=ONLY_ALICE).status_code == 200
    with as_principal(client, "dave", rbac.DEVELOPER):
        assert refused(upload_backend(client, name))
        assert upload_backend(client, "dave-calc").status_code == 201
    with as_principal(client, "alice", rbac.DEVELOPER):
        # 같은 파일이라 새 버전 없이 200 이다
        r = upload_backend(client, name)
        assert r.status_code == 200, r.text
