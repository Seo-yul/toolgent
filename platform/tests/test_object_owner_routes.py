"""P91 5.3절·5.4절: 소유자와 접근 기록의 라우트, 테넌트 멤버 목록, 응답의 소유자 칸.

여섯 종류의 두 라우트는 한 곳(`toolgent/api/_owners.py`)에서 지어 라우터마다 붙인다. 그래서 규칙은
Database 하나로 자세히 보고, 여섯 종류에는 붙었는지와 응답의 모양을 본다. 테스트 Mongo 가 있어야
한다. header 모드의 요청 주체는 platform-admin `header` 다.
"""

from __future__ import annotations

from typing import Any

import pytest

from tests.helpers.agents import BASE_PROVIDERS, create_agent, template_for
from tests.helpers.auth import as_principal, login, settle
from tests.helpers.clusters import default_cluster
from tests.helpers.consts import AG, BP, DS, GW, HUB, KB, MS, OTHER, SK, T2
from tests.helpers.data_services import created_database
from tests.helpers.gateways import gateway_up
from tests.helpers.hub import hub_env, shared_image_env
from tests.helpers.skills import created_skill
from toolgent.auth import rbac
from toolgent.store.base import utcnow
from toolgent.store.data_services import MongoDataServiceStore
from toolgent.store.hub import HubItem, HubK8s, HubSource, MongoHubStore
from toolgent.store.instances import MongoInstanceStore
from toolgent.store.skills import MongoSkillStore

ME = "header"
EMPTY = {"roles": [], "groups": [], "people": []}
EMPTY_ACCESS = {"manage": EMPTY, "use": EMPTY}
ALL = {"manage": True, "use": True, "owner": True}
# 소유자 칸의 네 키. 여섯 종류의 목록·상세·쓰기 응답이 모두 싣는다
OWNED_KEYS = ("owner", "access", "people", "permissions")
# 종류 → (경로 접두사, 그 라우터의 경로 id 인자)
ROUTES = {
    "agent": (AG, "agent_id"),
    "gateway": (GW, "gateway_id"),
    "mcp_server": (MS, "server_id"),
    "backend_api": (BP, "api_id"),
    "data_service": (DS, "ds_id"),
    "knowledge_base": (KB, "kb_id"),
}


def _members(mongo, roles: dict[str, str], tenant: str = "default") -> None:
    """tenant 의 소속 줄을 넣는다. 받는 사람과 목록의 사람은 멤버여야 한다."""
    for sub, role in roles.items():
        mongo["memberships"].update_one(
            {"sub": sub, "tenant": tenant},
            {"$set": {"role": role, "source": "manual", "updated_at": utcnow()}},
            upsert=True,
        )


def _ref(sub: str, *, member: bool = True) -> dict[str, Any]:
    return {"sub": sub, "name": sub, "member": member}


def _code(r) -> tuple[int, str]:
    return r.status_code, r.json()["detail"]["code"]


class _Lister:
    """header 항목을 만들 때 부르는 Tool 목록의 대역. 밖으로 나가지 않는다."""

    async def __call__(self, _client, url, headers=None):
        return ["echo"]


@pytest.fixture
def objects(client, fake_clusters, mongo, fake_pg) -> dict[str, tuple[str, str, str]]:
    """여섯 종류를 하나씩 만든다. 종류 → (경로 접두사, id, 컬렉션). MCP Server 는 게시돼 있다."""
    _cid, items, calc, _orders, _remote, _fake = hub_env(client, fake_clusters)
    bp = client.get(BP).json()[0]
    gw = gateway_up(client, items, name="a")
    assert client.patch("/settings", json={"llm_providers": BASE_PROVIDERS}).status_code == 200
    pg = created_database(client, "pg", "postgres")
    agent = create_agent(client, template_for(gw, pg))
    assert agent.status_code == 201, agent.text
    body = {"name": "faq", "data_service_id": pg["id"], "embedding": {"provider": "local-stub"}}
    kb = client.post(KB, json=body)
    assert kb.status_code == 201, kb.text
    _members(mongo, {"alice": rbac.DEVELOPER, "bob": rbac.VIEWER, "dave": rbac.DEVELOPER})
    return {
        "agent": (AG, agent.json()["id"], "agents"),
        "gateway": (GW, gw["id"], "gateways"),
        "mcp_server": (MS, calc["id"], "mcp_servers"),
        "backend_api": (BP, bp["id"], "backend_apis"),
        "data_service": (DS, pg["id"], "data_services"),
        "knowledge_base": (KB, kb.json()["id"], "knowledge_bases"),
    }


@pytest.fixture
def database(client, mongo) -> str:
    """규칙을 볼 Database. 소유자는 alice(developer)다."""
    default_cluster(client)
    ds = created_database(client, "pg", "postgres")
    _members(
        mongo,
        {
            "alice": rbac.DEVELOPER,
            "bob": rbac.VIEWER,
            "carol": rbac.DEVELOPER,
            "ta": rbac.TENANT_ADMIN,
        },
    )
    mongo.data_services.update_one({"_id": ds["id"]}, {"$set": {"owner": "alice"}})
    return f"{DS}/{ds['id']}"


# -- 테넌트 멤버 목록 -------------------------------------------------------------------------


def test_people_directory_names_members_and_needs_people_read(local_admin, mongo):
    """local 모드는 사용자의 표시 이름(없으면 사용자 이름)이다. developer 는 읽고 viewer 는 못
    읽는다 (people:read)."""
    users = {}
    for username, extra in (("kim", {"display_name": "Kim Min"}), ("lee", {})):
        body = {"username": username, "password": f"{username} password 1234", **extra}
        r = local_admin.post("/users", json=body)
        assert r.status_code == 201, r.text
        users[username] = r.json()["id"]
    members = [
        {"sub": users["kim"], "role": rbac.DEVELOPER},
        {"sub": users["lee"], "role": rbac.VIEWER},
    ]
    assert local_admin.put("/tenants/default/members", json=members).status_code == 200

    rows = local_admin.get("/tenants/default/people").json()
    assert rows == [
        {"sub": users["kim"], "name": "Kim Min", "role": rbac.DEVELOPER},
        {"sub": users["lee"], "name": "lee", "role": rbac.VIEWER},
    ]
    headers = {}
    for username in ("kim", "lee"):
        settle(mongo, username)
        r = login(local_admin, username, f"{username} password 1234")
        assert r.status_code == 200, r.text
        headers[username] = {"Authorization": f"Bearer {r.json()['access_token']}"}
    r = local_admin.get("/tenants/default/people", headers=headers["kim"])
    assert r.status_code == 200 and r.json() == rows
    r = local_admin.get("/tenants/default/people", headers=headers["lee"])
    assert r.status_code == 403 and r.json()["detail"]["scope"] == "people:read"
    # 멤버가 아닌 테넌트의 목록은 볼 수 없다
    assert local_admin.get("/tenants/other/people", headers=headers["kim"]).status_code == 403


# -- 여섯 종류 ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "kind",
    ["agent", "gateway", "mcp_server", "backend_api", "data_service", "knowledge_base"],
)
def test_owner_and_access_routes_on_each_kind(client, mongo, objects, kind):
    """넘기고 목록을 정하고, 목록·상세 응답이 같은 소유자 칸을 싣는다. 없는 id 는 404 다."""
    prefix, object_id, coll = objects[kind]
    url = f"{prefix}/{object_id}"
    r = client.put(f"{url}/owner", json={"sub": "alice"})
    assert r.status_code == 200, r.text
    assert r.json() == {
        "id": object_id,
        "owner": _ref("alice"),
        "access": EMPTY_ACCESS,
        "people": [],
        "permissions": ALL,
    }
    assert mongo[coll].find_one({"_id": object_id})["owner"] == "alice"

    record = {"manage": {"roles": ["developer"], "people": ["bob", "bob"]}}
    if kind == "agent":
        record["use"] = {"people": ["dave"]}
    r = client.put(f"{url}/access", json=record)
    assert r.status_code == 200, r.text
    got = r.json()
    assert got["access"]["manage"] == {"roles": ["developer"], "groups": [], "people": ["bob"]}
    assert got["people"] == [_ref("bob"), *([_ref("dave")] if kind == "agent" else [])]
    stored = mongo[coll].find_one({"_id": object_id})["access"]
    assert stored["manage"]["people"] == ["bob"]

    block = {k: got[k] for k in OWNED_KEYS}
    detail = client.get(url).json()
    assert {k: detail[k] for k in OWNED_KEYS} == block
    [row] = [d for d in client.get(prefix).json() if d["id"] == object_id]
    assert {k: row[k] for k in OWNED_KEYS} == block

    assert _code(client.put(f"{prefix}/nope/owner", json={"sub": "alice"}))[0] == 404
    assert _code(client.put(f"{prefix}/nope/access", json={}))[0] == 404


def test_route_names_are_audit_actions(openapi_spec):
    """감사 action 은 핸들러 이름이고 종류마다 다르다. 경로의 id 인자는 그 라우터의 다른 라우트와
    같은 이름이다."""
    paths = openapi_spec["paths"]
    for kind, (prefix, id_param) in ROUTES.items():
        for field in ("owner", "access"):
            op = paths[f"/api{prefix}/{{{id_param}}}/{field}"]["put"]
            assert op["operationId"].startswith(f"set_{kind}_{field}_"), op["operationId"]
            assert [p["name"] for p in op["parameters"] if p["in"] == "path"] == [id_param]
    assert paths["/api/hub/{item_id}/owner"]["put"]["operationId"].startswith("set_item_owner_")
    assert paths["/api/skills/{skill_id}/owner"]["put"]["operationId"].startswith(
        "set_skill_owner_"
    )
    assert paths["/api/tenants/{tenant}/people"]["get"]["operationId"].startswith(
        "list_tenant_people_"
    )


def test_owner_rule_on_a_database(client, database):
    """소유자(쓰기 scope 가 있는 동안)와 tenant-admin 만 넘기고 목록을 고친다. 받는 사람은
    developer 이상인 멤버이고, 목록에 새로 넣는 사람은 멤버다."""
    url = database
    # 다른 developer 와 viewer 인 소유자는 못 한다
    for sub, role in (("carol", rbac.DEVELOPER), ("alice", rbac.VIEWER)):
        with as_principal(client, sub, role):
            for path, body in (("owner", {"sub": sub}), ("access", {})):
                r = client.put(f"{url}/{path}", json=body)
                assert r.status_code == 403, r.text
                assert r.json()["detail"]["code"] == "forbidden"
                assert r.json()["detail"]["action"] == "owner"
    with as_principal(client, "alice", rbac.DEVELOPER):
        assert client.get(url).json()["permissions"] == ALL
        r = client.put(f"{url}/access", json={"manage": {"roles": ["tenant-admin"]}})
        assert r.status_code == 200, r.text
        # 목록이 아직 쓰기를 막지 않는다 (B1). 소유자는 계속 판정을 지난다
        assert r.json()["permissions"]["manage"] is True
        for sub in ("bob", "nobody"):
            r = client.put(f"{url}/owner", json={"sub": sub})
            assert _code(r) == (422, "invalid_owner"), r.text
        r = client.put(f"{url}/access", json={"manage": {"people": ["nobody"]}})
        assert _code(r) == (422, "unknown_person")
        assert r.json()["detail"]["people"] == ["nobody"]
        r = client.put(f"{url}/access", json={"manage": {"roles": ["owner"]}})
        assert _code(r) == (422, "invalid_role")
        r = client.put(f"{url}/access", json={"manage": {"people": []}, "extra": 1})
        assert r.status_code == 422
    with as_principal(client, "carol", rbac.DEVELOPER):
        assert client.get(url).json()["permissions"]["owner"] is False
    # tenant-admin 은 넘긴다. 넘긴 뒤 alice 는 더 못 한다
    with as_principal(client, "ta", rbac.TENANT_ADMIN):
        r = client.put(f"{url}/owner", json={"sub": "carol"})
        assert r.status_code == 200, r.text
        assert r.json()["owner"] == _ref("carol")
    with as_principal(client, "alice", rbac.DEVELOPER):
        assert client.put(f"{url}/owner", json={"sub": "alice"}).status_code == 403


def test_left_person_stays_in_the_record_and_answers_member_false(client, mongo, database):
    url = database
    assert client.put(f"{url}/access", json={"manage": {"people": ["bob"]}}).status_code == 200
    mongo["memberships"].delete_one({"sub": "bob", "tenant": "default"})
    mongo["memberships"].delete_one({"sub": "alice", "tenant": "default"})
    # 지금 기록에 있던 사람은 나갔어도 다시 저장된다
    r = client.put(f"{url}/access", json={"manage": {"people": ["bob"], "roles": ["viewer"]}})
    assert r.status_code == 200, r.text
    assert r.json()["people"] == [_ref("bob", member=False)]
    assert r.json()["owner"] == _ref("alice", member=False)


def test_gateway_use_is_unsupported(client, objects):
    prefix, gw_id, _coll = objects["gateway"]
    r = client.put(f"{prefix}/{gw_id}/access", json={"use": {"roles": ["viewer"]}})
    assert _code(r) == (422, "use_unsupported")


async def _stale(*_a, **_kw) -> bool:
    return False


def test_stale_save_is_409(client, database, monkeypatch):
    """읽은 seq 가 아니면 저장하지 않고 409 다."""
    monkeypatch.setattr(MongoDataServiceStore, "save_edit", _stale)
    assert _code(client.put(f"{database}/owner", json={"sub": "carol"})) == (
        409,
        "revision_conflict",
    )
    r = client.put(f"{database}/access", json={"manage": {"people": ["carol"]}})
    assert _code(r) == (409, "revision_conflict")
    # 바뀌는 것이 없으면 저장하지 않는다. 받는 사람의 앞뒤 공백은 떼고 본다
    assert client.put(f"{database}/owner", json={"sub": " alice "}).status_code == 200


def test_stale_save_on_an_instance_kind(client, mongo, objects, monkeypatch):
    """인스턴스 종류도 같다. 다시 읽은 문서가 삭제 중이면 409 deleting 이다."""
    prefix, ms_id, _coll = objects["mcp_server"]
    monkeypatch.setattr(MongoInstanceStore, "save_edit", _stale)
    r = client.put(f"{prefix}/{ms_id}/owner", json={"sub": "alice"})
    assert _code(r) == (409, "revision_conflict")
    r = client.put(f"{prefix}/{ms_id}/access", json={"manage": {"people": ["alice"]}})
    assert _code(r) == (409, "revision_conflict")
    mongo.mcp_servers.update_one({"_id": ms_id}, {"$set": {"state": "deleting"}})
    assert _code(client.put(f"{prefix}/{ms_id}/owner", json={"sub": "alice"})) == (409, "deleting")


def test_hand_over_writes_published_items(client, mongo, objects):
    """MCP Server·Gateway·Agent 를 넘기면 게시 항목의 created_by 도 같은 사람이다. 게시 항목의
    소유자는 원본을 따라서 허브 라우트로는 넘기지 못한다."""
    _p, gw_id, _c = objects["gateway"]
    pub = client.post(f"{GW}/{gw_id}/publish", json={})
    assert pub.status_code == 201, pub.text
    _p, agent_id, _c = objects["agent"]
    agent_item = HubItem(
        tenant="default",
        name="support-agent",
        kind="agent",
        source=HubSource(agent_id=agent_id),
        cluster_id=mongo.agents.find_one({"_id": agent_id})["cluster_id"] or "c1",
        k8s=HubK8s(kind=None, name="agent-support", namespace="toolgent-default"),
        created_by=ME,
    )
    mongo.hub_items.insert_one(agent_item.to_doc())
    for kind, field in (
        ("mcp_server", "source.instance_id"),
        ("gateway", "source.gateway_instance_id"),
        ("agent", "source.agent_id"),
    ):
        prefix, object_id, _coll = objects[kind]
        assert client.put(f"{prefix}/{object_id}/owner", json={"sub": "dave"}).status_code == 200
        [item] = list(mongo.hub_items.find({field: object_id}))
        assert item["created_by"] == "dave", kind
        row = client.get(f"{HUB}/{item['_id']}").json()
        assert row["owner"] == _ref("dave")
        assert row["permissions"]["owner"] is False
        r = client.put(f"{HUB}/{item['_id']}/owner", json={"sub": "alice"})
        assert _code(r) == (409, "owner_follows_source")
    # 두 저장 사이에서 멈췄어도 답은 원본을 읽고, 같은 요청을 다시 보내면 항목도 끝난다
    prefix, ms_id, _coll = objects["mcp_server"]
    mongo.mcp_servers.update_one({"_id": ms_id}, {"$set": {"owner": "alice"}})
    item = mongo.hub_items.find_one({"source.instance_id": ms_id})
    assert client.get(f"{HUB}/{item['_id']}").json()["owner"] == _ref("alice")
    assert client.put(f"{prefix}/{ms_id}/owner", json={"sub": "alice"}).status_code == 200
    assert mongo.hub_items.find_one({"_id": item["_id"]})["created_by"] == "alice"


def test_published_item_follows_the_source_after_a_race(client, mongo, objects, monkeypatch):
    """원본을 쓴 뒤 다른 요청이 먼저 넘겼어도, 항목은 다시 읽은 원본의 지금 소유자를 적는다."""
    prefix, ms_id, _coll = objects["mcp_server"]
    save = MongoInstanceStore.save_edit

    async def then_another(self, doc, names):
        saved = await save(self, doc, names)
        await self.coll.update_one({"_id": doc.id}, {"$set": {"owner": "alice"}})
        return saved

    monkeypatch.setattr(MongoInstanceStore, "save_edit", then_another)
    r = client.put(f"{prefix}/{ms_id}/owner", json={"sub": "dave"})
    assert r.status_code == 200, r.text
    assert r.json()["owner"] == _ref("alice")
    item = mongo.hub_items.find_one({"source.instance_id": ms_id})
    assert item["created_by"] == "alice"


# -- 허브 항목과 Skill --------------------------------------------------------------------


def test_hub_item_owner_route(client, mongo, objects):
    """원본이 없는 항목은 그 항목의 소유자와 tenant-admin 이 넘긴다. header 항목은 값을 바꿀
    사람(`auth.created_by`)도 함께 바뀐다."""
    client.app.state.hub_service.tool_lister = _Lister()
    _members(mongo, {"carol": rbac.DEVELOPER})
    body = {
        "name": "outside",
        "kind": "entry",
        "url": "https://outside.example.com/mcp",
        "transport": "streamable-http",
        "auth": {"kind": "header", "header_name": "Authorization", "header_value": "Bearer x"},
    }
    r = client.post(HUB, json=body)
    assert r.status_code == 201, r.text
    item = r.json()
    assert item["owner"] == _ref(ME, member=False)
    assert item["permissions"]["owner"] is True
    url = f"{HUB}/{item['id']}/owner"
    with as_principal(client, "carol", rbac.DEVELOPER):
        r = client.put(url, json={"sub": "carol"})
        assert r.status_code == 403 and r.json()["detail"]["action"] == "owner"
    r = client.put(url, json={"sub": "alice"})
    assert r.status_code == 200, r.text
    assert r.json()["owner"] == _ref("alice")
    stored = mongo.hub_items.find_one({"_id": item["id"]})
    assert stored["created_by"] == "alice" and stored["auth"]["created_by"] == "alice"
    with as_principal(client, "alice", rbac.DEVELOPER):
        assert client.get(f"{HUB}/{item['id']}").json()["permissions"]["owner"] is True
        r = client.put(url, json={"sub": "bob"})
        assert _code(r) == (422, "invalid_owner")
        r = client.put(url, json={"sub": "carol"})
        assert r.status_code == 200, r.text
    rows = {i["id"]: i for i in client.get(HUB).json()}
    assert rows[item["id"]]["owner"] == _ref("carol")


def test_hub_item_owner_stale_save_is_409(client, mongo, objects, monkeypatch):
    remote = next(i for i in client.get(HUB).json() if i["kind"] == "remote")
    monkeypatch.setattr(MongoHubStore, "save_owner", _stale)
    r = client.put(f"{HUB}/{remote['id']}/owner", json={"sub": "alice"})
    assert _code(r) == (409, "revision_conflict")
    mongo.hub_items.update_one({"_id": remote["id"]}, {"$set": {"state": "deleting"}})
    r = client.put(f"{HUB}/{remote['id']}/owner", json={"sub": "alice"})
    assert _code(r) == (409, "deleting")


def test_shared_hub_item_hides_the_owner_from_other_tenants(client, mongo, fake_clusters):
    """다른 테넌트가 공유받은 항목의 소유자는 그 테넌트의 사람이라 null 이고, 그 테넌트의
    문맥에서는 platform-admin 도 넘기지 못한다."""
    item, _fake = shared_image_env(client, fake_clusters)
    _members(mongo, {"alice": rbac.DEVELOPER})
    assert client.put(f"{HUB}/{item['id']}/owner", json={"sub": "alice"}).status_code == 200
    assert client.get(f"{HUB}/{item['id']}").json()["owner"] == _ref("alice")
    _members(mongo, {"alice": rbac.DEVELOPER}, tenant=OTHER)
    row = client.get(f"{HUB}/{item['id']}", headers=T2).json()
    assert row["owner"] is None and row["permissions"]["owner"] is False
    [listed] = [i for i in client.get(HUB, headers=T2).json() if i["id"] == item["id"]]
    assert listed["owner"] is None
    r = client.put(f"{HUB}/{item['id']}/owner", json={"sub": "alice"}, headers=T2)
    assert r.status_code == 403 and r.json()["detail"]["action"] == "owner"


def test_skill_owner_route(client, mongo):
    skill = created_skill(client)
    assert skill["owner"] == _ref(ME, member=False)
    assert skill["permissions"]["owner"] is True
    _members(mongo, {"alice": rbac.DEVELOPER, "bob": rbac.VIEWER, "carol": rbac.DEVELOPER})
    url = f"{SK}/{skill['id']}/owner"
    with as_principal(client, "carol", rbac.DEVELOPER):
        assert client.get(f"{SK}/{skill['id']}").json()["permissions"]["owner"] is False
        r = client.put(url, json={"sub": "carol"})
        assert r.status_code == 403 and r.json()["detail"]["action"] == "owner"
    r = client.put(url, json={"sub": "alice"})
    assert r.status_code == 200, r.text
    assert r.json()["owner"] == _ref("alice")
    assert mongo.skills.find_one({"_id": skill["id"]})["owner"] == "alice"
    with as_principal(client, "alice", rbac.DEVELOPER):
        assert client.get(f"{SK}/{skill['id']}").json()["permissions"]["owner"] is True
        assert _code(client.put(url, json={"sub": "bob"})) == (422, "invalid_owner")
        assert client.put(url, json={"sub": "carol"}).status_code == 200
    [row] = client.get(SK).json()
    assert row["owner"] == _ref("carol")


def test_skill_owner_stale_save_is_409(client, mongo, monkeypatch):
    skill = created_skill(client)
    _members(mongo, {"alice": rbac.DEVELOPER})
    monkeypatch.setattr(MongoSkillStore, "save_owner", _stale)
    r = client.put(f"{SK}/{skill['id']}/owner", json={"sub": "alice"})
    assert _code(r) == (409, "revision_conflict")


def test_shared_skill_hides_the_owner_from_other_tenants(client, mongo):
    skill = created_skill(client)
    _members(mongo, {"alice": rbac.DEVELOPER})
    _members(mongo, {"alice": rbac.DEVELOPER}, tenant=OTHER)
    assert client.put(f"{SK}/{skill['id']}/owner", json={"sub": "alice"}).status_code == 200
    shared = {"view": {"tenants": [OTHER]}, "consume": {"tenants": [OTHER]}}
    assert client.put(f"{SK}/{skill['id']}/access", json=shared).status_code == 200
    row = client.get(f"{SK}/{skill['id']}", headers=T2).json()
    assert row["owner"] is None and row["permissions"]["owner"] is False
    [listed] = client.get(SK, headers=T2).json()
    assert listed["owner"] is None
    r = client.put(f"{SK}/{skill['id']}/owner", json={"sub": "alice"}, headers=T2)
    assert r.status_code == 403 and r.json()["detail"]["action"] == "owner"
