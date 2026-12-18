"""P91 5.2절·5.3절: 허브 항목과 Skill 의 정책은 소유자 규칙을 따르고, 게시한 항목의 manage 는
원본의 manage 도 본다.

게시한 항목(internal·published·agent)을 지우거나 고치는 판정과 응답의 `permissions.manage` 는
원본의 편집 목록을 함께 보고, 원본이 없어지면 항목의 정책만 본다. 테스트 Mongo 가 있어야 한다.
header 모드의 요청 주체는 platform-admin `header` 다.
"""

from __future__ import annotations

from typing import Any

import pytest

from tests.helpers.auth import as_principal
from tests.helpers.consts import GW, HUB, MS, SK
from tests.helpers.owners import ONLY_ALICE, members, refused, six_kinds
from tests.helpers.skills import created_skill
from toolgent.auth import rbac


@pytest.fixture
def objects(client, fake_clusters, mongo, fake_pg) -> dict[str, tuple[str, str, str]]:
    return six_kinds(client, fake_clusters, mongo)


def _hub_item(client, field: str, source_id: str) -> dict[str, Any]:
    [item] = [i for i in client.get(HUB).json() if i["source"].get(field) == source_id]
    return item


def test_published_item_manage_needs_the_source(client, mongo, objects):
    """게시한 항목을 지우거나 고치는 것은 원본의 편집 목록에 든 사람만이다. 항목의 정책만으로는
    지나지 못하고, 응답의 `permissions.manage` 와 MCP Server 의 `hub_item.permissions` 도 같다.
    원본이 없어지면 항목의 정책만 본다."""
    _p, gw_id, _c = objects["gateway"]
    assert client.post(f"{GW}/{gw_id}/publish", json={}).status_code == 201
    item = _hub_item(client, "gateway_instance_id", gw_id)
    assert client.put(f"{GW}/{gw_id}/access", json=ONLY_ALICE).status_code == 200
    _p, ms_id, _c = objects["mcp_server"]
    assert client.put(f"{MS}/{ms_id}/access", json=ONLY_ALICE).status_code == 200
    calc = _hub_item(client, "instance_id", ms_id)
    with as_principal(client, "dave", rbac.DEVELOPER):
        assert client.get(f"{HUB}/{item['id']}").json()["permissions"]["manage"] is False
        [row] = [i for i in client.get(HUB).json() if i["id"] == item["id"]]
        assert row["permissions"]["manage"] is False
        assert client.get(f"{MS}/{ms_id}").json()["hub_item"]["permissions"]["manage"] is False
        assert refused(client.delete(f"{HUB}/{item['id']}"))
        assert refused(client.delete(f"{HUB}/{calc['id']}"))
        assert refused(client.post(f"{HUB}/{item['id']}/refresh-tools"))
        assert refused(client.delete(f"{MS}/{ms_id}/publish"))
    with as_principal(client, "alice", rbac.DEVELOPER):
        assert client.get(f"{HUB}/{item['id']}").json()["permissions"]["manage"] is True
        assert client.get(f"{MS}/{ms_id}").json()["hub_item"]["permissions"]["manage"] is True
        # calculator 는 Gateway a 가 쓰므로 판정을 지나 409 in_use 다
        r = client.delete(f"{HUB}/{calc['id']}")
        assert r.status_code == 409 and r.json()["detail"]["code"] == "in_use", r.text
        r = client.delete(f"{HUB}/{item['id']}")
        assert r.status_code == 200, r.text
    # 원본이 지워진 항목은 그 정책만 본다
    assert client.post(f"{GW}/{gw_id}/publish", json={}).status_code == 201
    item = _hub_item(client, "gateway_instance_id", gw_id)
    mongo.gateways.delete_one({"_id": gw_id})
    with as_principal(client, "dave", rbac.DEVELOPER):
        assert client.get(f"{HUB}/{item['id']}").json()["permissions"]["manage"] is True
        r = client.delete(f"{HUB}/{item['id']}")
        assert r.status_code == 200, r.text


def test_hub_item_policy_follows_the_owner_rule(client, mongo, objects):
    """항목의 정책은 그 항목의 소유자와 tenant-admin 이 고친다. 게시한 항목은 원본의 소유자다.
    manage 목록에 든 developer 라도 소유자가 아니면 action owner 로 거절된다."""
    members(mongo, {"ta": rbac.TENANT_ADMIN})
    remote = next(i for i in client.get(HUB).json() if i["kind"] == "remote")
    mongo.hub_items.update_one({"_id": remote["id"]}, {"$set": {"created_by": "alice"}})
    narrow = {"view": {"roles": ["developer"]}}
    url = f"{HUB}/{remote['id']}/access"
    with as_principal(client, "dave", rbac.DEVELOPER):
        assert client.get(f"{HUB}/{remote['id']}").json()["permissions"]["owner"] is False
        r = client.put(url, json=narrow)
        assert r.status_code == 403 and r.json()["detail"]["action"] == "owner", r.text
    for sub, role in (("alice", rbac.DEVELOPER), ("ta", rbac.TENANT_ADMIN)):
        with as_principal(client, sub, role):
            assert client.get(f"{HUB}/{remote['id']}").json()["permissions"]["owner"] is True
            assert client.put(url, json=narrow).status_code == 200, sub
    # 게시한 MCP Server 의 항목은 원본의 소유자가 고친다
    _p, ms_id, _c = objects["mcp_server"]
    assert client.put(f"{MS}/{ms_id}/owner", json={"sub": "alice"}).status_code == 200
    calc = _hub_item(client, "instance_id", ms_id)
    with as_principal(client, "dave", rbac.DEVELOPER):
        r = client.put(f"{HUB}/{calc['id']}/access", json=narrow)
        assert r.status_code == 403 and r.json()["detail"]["action"] == "owner", r.text
    with as_principal(client, "alice", rbac.DEVELOPER):
        assert client.get(f"{HUB}/{calc['id']}").json()["permissions"]["owner"] is True
        assert client.put(f"{HUB}/{calc['id']}/access", json=narrow).status_code == 200


def test_skill_policy_follows_the_owner_rule(client, mongo):
    """Skill 의 정책은 소유자와 tenant-admin 이 고친다. 다른 developer 는 action owner 로
    거절된다."""
    skill = created_skill(client)
    members(mongo, {"alice": rbac.DEVELOPER, "carol": rbac.DEVELOPER, "ta": rbac.TENANT_ADMIN})
    assert client.put(f"{SK}/{skill['id']}/owner", json={"sub": "alice"}).status_code == 200
    narrow = {"view": {"roles": ["developer"]}}
    url = f"{SK}/{skill['id']}/access"
    with as_principal(client, "carol", rbac.DEVELOPER):
        r = client.put(url, json=narrow)
        assert r.status_code == 403 and r.json()["detail"]["action"] == "owner", r.text
    for sub, role in (("alice", rbac.DEVELOPER), ("ta", rbac.TENANT_ADMIN)):
        with as_principal(client, sub, role):
            assert client.put(url, json=narrow).status_code == 200, sub
