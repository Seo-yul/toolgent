"""P91 5.5절: 누가 Agent 와 대화하는가.

홈 챗의 목록(`GET /agents/summary`)은 부른 사람이 대화할 수 있는(use) Agent 만 들고, 턴 라우트
(채팅, 다시 생성, 결정)와 그 앞의 깨우기, 채팅 첨부 올리기와 지우기는 그 Agent 의 use 를
판정한다. 대화 목록이 비면 viewer 이상이고, 편집 목록(manage)에 든 사람과 소유자, tenant-admin
은 늘 대화한다. 남의 대기 호출과 공유된 대화의 승인자는 `test_session_readers_routes.py` 가,
평가 목록과 내보내기의 승인자는 `test_agent_feedback.py` 가 본다.
"""

from __future__ import annotations

from typing import Any

from tests.helpers.agent_runtime import DeployedAgent, chat_upload, deployed_agent
from tests.helpers.auth import as_principal
from tests.helpers.consts import AG
from tests.helpers.http import detail_code
from tests.test_agent_chat_api import REGENERATE_FEATURES, _add_regenerate
from toolgent.auth import rbac


def _lists(mongo, agent: DeployedAgent, **fields: Any) -> None:
    """Agent 의 소유자와 접근 기록을 바꾼다. 키는 `owner`, `manage`, `use` 이고 목록은 사람이다."""
    update = {k if k == "owner" else f"access.{k}.people": v for k, v in fields.items()}
    mongo["agents"].update_one({"_id": agent.id}, {"$set": update})


def test_home_chat_lists_only_the_agents_the_caller_may_chat_with(client, fake_clusters, mongo):
    agent = deployed_agent(client, fake_clusters, mongo)

    def listed(sub: str, role: str) -> list[str]:
        with as_principal(client, sub, role):
            return [a["id"] for a in client.get(f"{AG}/summary").json()]

    # 목록이 비면 viewer 이상이다
    assert listed("viewer-1", rbac.VIEWER) == [agent.id]
    _lists(mongo, agent, manage=["dev-2"], use=["viewer-2"])
    assert listed("viewer-1", rbac.VIEWER) == []
    assert listed("dev-1", rbac.DEVELOPER) == []
    assert listed("viewer-2", rbac.VIEWER) == [agent.id]
    # 편집하는 사람은 대화도 한다
    assert listed("dev-2", rbac.DEVELOPER) == [agent.id]
    assert listed("admin-1", rbac.TENANT_ADMIN) == [agent.id]
    _lists(mongo, agent, owner="viewer-3")
    assert listed("viewer-3", rbac.VIEWER) == [agent.id]


def test_turn_routes_refuse_a_person_off_the_chat_list_before_the_runtime(
    client, fake_clusters, mongo
):
    """채팅, 다시 생성, 결정은 런타임을 부르기 전에 403 `forbidden`(`action: use`)이다. 대화
    목록이 이름 댄 viewer 는 채팅하고 다시 생성한다."""
    agent = deployed_agent(client, fake_clusters, mongo, features=REGENERATE_FEATURES)
    _add_regenerate(agent.runtime)
    _lists(mongo, agent, manage=["dev-2"], use=["viewer-2"])
    turns = {
        "chat": lambda: client.post(f"{agent.url}/chat", json={"message": "hi"}),
        "regenerate": lambda: client.post(f"{agent.url}/sessions/s1/regenerate", json={}),
        "decisions": lambda: client.post(
            f"{agent.url}/sessions/s1/decisions", json={"decisions": [{"type": "approve"}]}
        ),
    }
    assert agent.runtime is not None
    before = len(agent.runtime.state.calls)
    for sub, role in (("viewer-1", rbac.VIEWER), ("dev-1", rbac.DEVELOPER)):
        with as_principal(client, sub, role):
            for name, send in turns.items():
                r = send()
                assert detail_code(r) == (403, "forbidden"), (sub, name)
                assert r.json()["detail"]["action"] == "use", (sub, name)
    assert len(agent.runtime.state.calls) == before
    for sub, role in (("viewer-2", rbac.VIEWER), ("dev-2", rbac.DEVELOPER)):
        with as_principal(client, sub, role):
            assert client.post(f"{agent.url}/chat", json={"message": "hi"}).status_code == 200
            r = client.post(f"{agent.url}/sessions/s1/regenerate", json={})
            assert r.status_code == 200, r.text
    # 없는 Agent 는 판정 전에 404 다
    assert client.post(f"{AG}/nope/chat", json={"message": "hi"}).status_code == 404


def test_waking_and_uploading_follow_the_turn(client, fake_clusters, mongo):
    """깨우기와 채팅 첨부는 턴 앞의 일이라 같은 use 를 판정한다. 대화 목록 밖의 사람은 Agent 를
    깨우지도, 파일을 올리거나 지우지도 못한다. 잠재우기는 편집(manage)이라 여기에 없다."""
    agent = deployed_agent(client, fake_clusters, mongo)
    _lists(mongo, agent, use=["viewer-2"])
    with as_principal(client, "viewer-1", rbac.VIEWER):
        woke = client.post(f"{agent.url}/wake")
        uploaded = chat_upload(client, agent.id, "a.txt", b"hello")
        removed = client.delete(f"{agent.url}/uploads/up-1")
    for r in (woke, uploaded, removed):
        assert detail_code(r) == (403, "forbidden") and r.json()["detail"]["action"] == "use"
    with as_principal(client, "viewer-2", rbac.VIEWER):
        assert client.post(f"{agent.url}/wake").status_code == 202
        # 없는 업로드를 지워도 204 다. 이미 보냈거나 만료된 칩과 같다
        assert client.delete(f"{agent.url}/uploads/up-1").status_code == 204
