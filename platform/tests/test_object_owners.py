"""P91 5.1절·5.7절: 만들고 복제하고 게시할 때 적는 소유자와, 시작할 때마다 도는 소유자 채우기.
테스트 Mongo 가 있어야 한다. header 모드의 요청 주체는 사람 sub `header` 다."""

from __future__ import annotations

from typing import Any

import pytest

from tests.helpers.agent_runtime import deployed_agent
from tests.helpers.agents import template_for
from tests.helpers.auth import as_principal
from tests.helpers.clusters import default_cluster
from tests.helpers.consts import AG, GW, HUB, KB, MS, SK
from tests.helpers.data_services import created_database
from tests.helpers.gateways import gateway_up
from tests.helpers.http import api_client, make_app
from tests.helpers.hub import hub_env
from tests.helpers.previews import start_preview
from tests.helpers.skills import created_skill
from toolgent.auth.object_access import person_owner
from toolgent.services.owners import fill_owners
from toolgent.store.hub import ITEM_KEYS

ME = "header"
EMPTY = {"roles": [], "groups": [], "people": []}
EMPTY_ACCESS = {"manage": EMPTY, "use": EMPTY}


def _owner(mongo, coll: str, doc_id: str) -> Any:
    return mongo[coll].find_one({"_id": doc_id})["owner"]


def _no_new_hub_keys(mongo) -> None:
    for doc in mongo.hub_items.find():
        assert "owner" not in doc
        assert set(doc) <= ITEM_KEYS, set(doc) - ITEM_KEYS


def test_person_owner() -> None:
    assert person_owner("u1") == "u1"
    for sub in (None, "", "svc:agent:x", "sa:robot"):
        assert person_owner(sub) is None


def test_hub_env_kinds_and_published_items(client, fake_clusters, mongo):
    """MCP Server, Backend API, Data Service, Gateway 와 그 게시 항목, remote 항목."""
    _cid, items, calc, _orders, _remote, _fake = hub_env(client, fake_clusters)
    for coll in ("mcp_servers", "backend_apis", "data_services"):
        docs = list(mongo[coll].find())
        assert docs and all(d["owner"] == ME and d["access"] == EMPTY_ACCESS for d in docs)
    # 게시한 internal 항목은 원본의 소유자를, 직접 만든 entry 항목은 만든 사람을 적는다
    internal = mongo.hub_items.find_one({"source.instance_id": calc["id"]})
    assert internal["created_by"] == ME
    entry = {"name": "plain", "kind": "entry", "url": "https://mcp.example/mcp"}
    r = client.post(HUB, json={**entry, "transport": "streamable-http"})
    assert r.status_code == 201, r.text
    assert mongo.hub_items.find_one({"_id": r.json()["id"]})["created_by"] == ME
    # 복제한 사람이 복제본의 소유자이고 접근 기록은 빈다
    mongo.mcp_servers.update_one(
        {"_id": calc["id"]}, {"$set": {"access.manage.people": [ME], "owner": "someone"}}
    )
    with as_principal(client, "alice", "developer"):
        r = client.post(f"{MS}/{calc['id']}/clone", json={"name": "calc-copy"})
    assert r.status_code == 201, r.text
    copy = mongo.mcp_servers.find_one({"_id": r.json()["id"]})
    assert copy["owner"] == "alice" and copy["access"] == EMPTY_ACCESS
    # Gateway 와 게시한 published 항목
    gw = gateway_up(client, items, name="a")
    assert _owner(mongo, "gateways", gw["id"]) == ME
    mongo.gateways.update_one({"_id": gw["id"]}, {"$set": {"owner": "gw-owner"}})
    pub = client.post(f"{GW}/{gw['id']}/publish", json={})
    assert pub.status_code == 201, pub.text
    assert mongo.hub_items.find_one({"_id": pub.json()["id"]})["created_by"] == "gw-owner"
    _no_new_hub_keys(mongo)


@pytest.fixture
def pub_client(settings, mongo, fake_clusters, fake_secrets):
    app = make_app(
        settings, fake_clusters, fake_secrets, runs_enabled=True, runs_workers_enabled=False
    )
    with api_client(app) as c:
        yield c


def _callable_spec(gw: dict[str, Any], ds: dict[str, Any]) -> dict[str, Any]:
    spec = template_for(gw, ds)
    spec["service"].setdefault("budget", {})["session_tokens"] = 20_000
    return spec


def test_agent_clone_preview_and_published_item(pub_client, fake_clusters, mongo):
    client = pub_client
    agent = deployed_agent(
        client,
        fake_clusters,
        mongo,
        spec=_callable_spec,
        runtime=False,
        features="runs,turn_tokens",
    )
    assert _owner(mongo, "agents", agent.id) == ME
    # 미리 보기는 원본으로 판정하므로 소유자가 없다
    preview = start_preview(client, agent.id)
    assert mongo.agents.find_one({"_id": preview.id})["owner"] is None
    # 복제본은 복제한 사람의 것이고 기록은 빈다
    mongo.agents.update_one({"_id": agent.id}, {"$set": {"access.use.people": [ME]}})
    with as_principal(client, "alice", "developer"):
        r = client.post(f"{AG}/{agent.id}/clone", json={"name": "copy"})
    assert r.status_code == 201, r.text
    copy = mongo.agents.find_one({"_id": r.json()["id"]})
    assert copy["owner"] == "alice" and copy["access"] == EMPTY_ACCESS
    # 게시한 agent 항목은 원본의 소유자를 적는다
    mongo.agents.update_one({"_id": agent.id}, {"$set": {"owner": "agent-owner"}})
    r = client.post(f"{agent.url}/publish", json={"description": "Answers billing questions"})
    assert r.status_code == 201, r.text
    assert mongo.hub_items.find_one({"_id": r.json()["id"]})["created_by"] == "agent-owner"
    _no_new_hub_keys(mongo)


def test_skill_create_and_clone(client, mongo):
    skill = created_skill(client)
    assert _owner(mongo, "skills", skill["id"]) == ME
    with as_principal(client, "alice", "developer"):
        r = client.post(f"{SK}/{skill['id']}/clone", json={"name": "copy"})
    assert r.status_code == 201, r.text
    assert _owner(mongo, "skills", r.json()["id"]) == "alice"


def test_knowledge_base_create(client, mongo, fake_pg):
    default_cluster(client)
    providers = [{"name": "stub-e2e", "kind": "stub"}]
    assert client.patch("/settings", json={"llm_providers": providers}).status_code == 200
    ds = created_database(
        client, "pg", "postgres", host="pg.svc", port=5432, password="pg-pass", username="alice"
    )
    body = {"name": "faq", "data_service_id": ds["id"], "embedding": {"provider": "stub-e2e"}}
    r = client.post(KB, json=body)
    assert r.status_code == 201, r.text
    doc = mongo.knowledge_bases.find_one({"_id": r.json()["id"]})
    assert doc["owner"] == ME and doc["access"] == EMPTY_ACCESS


# -- 시작 단계 -------------------------------------------------------------------------------


def _seed(mongo) -> None:
    """소유자 칸이 없는 옛 문서들. 판정에 필요한 칸만 둔다."""
    mongo.agents.insert_many(
        [
            {"_id": "a1", "tenant": "t", "name": "a1", "updated_by": "u1"},
            {"_id": "a2", "tenant": "t", "name": "a2", "updated_by": "svc:agent:x"},
            {"_id": "a3", "tenant": "t", "name": "a3", "updated_by": None},
            # 미리 보기는 채우지 않는다
            {
                "_id": "a4",
                "tenant": "t",
                "name": "a4",
                "updated_by": "u1",
                "preview": {"source": "a1"},
            },
            # 이미 있는 소유자는 그대로다
            {"_id": "a5", "tenant": "t", "name": "a5", "updated_by": "u1", "owner": "kept"},
        ]
    )
    for coll in ("gateways", "mcp_servers", "backend_apis", "data_services", "knowledge_bases"):
        mongo[coll].insert_one({"_id": f"{coll}-1", "tenant": "t", "name": "x", "updated_by": "u2"})
    mongo.mcp_servers.insert_one(
        {"_id": "m-none", "tenant": "t", "name": "y", "updated_by": "sa:r"}
    )
    mongo.skills.insert_one({"_id": "s1", "tenant": "t", "name": "s1"})
    mongo.skill_revisions.insert_many(
        [
            {"_id": "r2", "skill_id": "s1", "revision": 2, "created_by": "bob"},
            {"_id": "r1", "skill_id": "s1", "revision": 1, "created_by": "alice"},
        ]
    )
    rows: list[tuple[str, str, dict[str, Any]]] = [
        ("h-int", "internal", {"source": {"instance_id": "mcp_servers-1"}}),
        ("h-pub", "published", {"source": {"gateway_instance_id": "gateways-1"}}),
        ("h-agent", "agent", {"source": {"agent_id": "a1"}}),
        ("h-head", "entry", {"auth": {"kind": "header", "created_by": "carol"}}),
        # 소유자를 찾지 못하는 항목은 쓰지 않는다
        ("h-none", "internal", {"source": {"instance_id": "m-none"}}),
        ("h-remote", "remote", {}),
        ("h-set", "agent", {"source": {"agent_id": "a2"}, "created_by": "x"}),
        # 주인 테넌트가 없는 플랫폼 항목은 건너뛴다
        ("h-platform", "platform", {"tenant": ""}),
    ]
    mongo.hub_items.insert_many(
        [
            {
                "_id": i,
                "name": i,
                "display_name": i,
                "tenant": "t",
                "cluster_id": "c",
                "kind": kind,
                "k8s": {"name": i, "namespace": "ns"},
                **fields,
            }
            for i, kind, fields in rows
        ]
    )


def test_fill_owners_at_start(client, mongo):
    _seed(mongo)
    db = client.app.state.backend_apis.db
    counts = client.portal.call(fill_owners, db)
    assert counts == {"records": 9, "skills": 1, "hub_items": 4}
    owners = {d["_id"]: d.get("owner", "absent") for d in mongo.agents.find()}
    assert owners == {"a1": "u1", "a2": None, "a3": None, "a4": "absent", "a5": "kept"}
    for coll in ("gateways", "mcp_servers", "backend_apis", "data_services", "knowledge_bases"):
        assert _owner(mongo, coll, f"{coll}-1") == "u2"
    assert _owner(mongo, "mcp_servers", "m-none") is None
    assert _owner(mongo, "skills", "s1") == "alice"
    created = {d["_id"]: d.get("created_by", "absent") for d in mongo.hub_items.find()}
    assert created == {
        "h-int": "u2",
        "h-pub": "u2",
        "h-agent": "u1",
        "h-head": "carol",
        "h-none": "absent",
        "h-remote": "absent",
        "h-set": "x",
        "h-platform": "absent",
    }
    # 두 번째 실행은 아무것도 바꾸지 않고, seq 는 어디서도 오르지 않는다
    before = {c: list(mongo[c].find()) for c in ("agents", "skills", "hub_items")}
    assert client.portal.call(fill_owners, db) == {"records": 0, "skills": 0, "hub_items": 0}
    assert before == {c: list(mongo[c].find()) for c in ("agents", "skills", "hub_items")}
    assert all("seq" not in d for docs in before.values() for d in docs)
