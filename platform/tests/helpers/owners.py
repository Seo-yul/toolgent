"""소유자와 접근 기록(P91)을 보는 테스트가 함께 쓰는 도우미.

테넌트 소속 줄 넣기(`members`), 여섯 종류를 하나씩 만들기(`six_kinds`), 규칙을 볼 Database 하나
(`owned_database`), 객체 판정의 거절 읽기(`refused`)다. 테스트 Mongo 가 있어야 한다. header
모드의 요청 주체는 platform-admin `header` 다.
"""

from __future__ import annotations

from tests.helpers.agents import BASE_PROVIDERS, create_agent, template_for
from tests.helpers.clusters import default_cluster
from tests.helpers.consts import AG, BP, DS, GW, KB, MS
from tests.helpers.data_services import created_database
from tests.helpers.gateways import gateway_up
from tests.helpers.hub import hub_env
from toolgent.auth import rbac
from toolgent.store.base import utcnow

# 편집 목록에 alice 하나만 둔 접근 기록 (`PUT .../access` 본문)
ONLY_ALICE = {"manage": {"people": ["alice"]}}


def members(mongo, roles: dict[str, str], tenant: str = "default") -> None:
    """tenant 의 소속 줄을 넣는다. 받는 사람과 목록의 사람은 멤버여야 한다."""
    for sub, role in roles.items():
        mongo["memberships"].update_one(
            {"sub": sub, "tenant": tenant},
            {"$set": {"role": role, "source": "manual", "updated_at": utcnow()}},
            upsert=True,
        )


def six_kinds(client, fake_clusters, mongo) -> dict[str, tuple[str, str, str]]:
    """여섯 종류를 하나씩 만든다. 종류 → (경로 접두사, id, 컬렉션). MCP Server 는 게시돼 있다.
    alice(developer), bob(viewer), dave(developer)가 멤버다."""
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
    members(mongo, {"alice": rbac.DEVELOPER, "bob": rbac.VIEWER, "dave": rbac.DEVELOPER})
    return {
        "agent": (AG, agent.json()["id"], "agents"),
        "gateway": (GW, gw["id"], "gateways"),
        "mcp_server": (MS, calc["id"], "mcp_servers"),
        "backend_api": (BP, bp["id"], "backend_apis"),
        "data_service": (DS, pg["id"], "data_services"),
        "knowledge_base": (KB, kb.json()["id"], "knowledge_bases"),
    }


def owned_database(client, mongo) -> str:
    """규칙을 볼 Database 의 경로. 소유자는 alice(developer)이고 bob(viewer), carol(developer),
    ta(tenant-admin)가 멤버다."""
    default_cluster(client)
    ds = created_database(client, "pg", "postgres")
    members(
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


def refused(r, action: str = "manage") -> bool:
    """객체 판정의 거절인가. 403 `forbidden` 이고 본문의 `action` 이 무엇이 모자랐는지 말한다."""
    return r.status_code == 403 and r.json()["detail"].get("action") == action
