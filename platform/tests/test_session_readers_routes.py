"""P90 A2: 읽기 라우트가 세션의 내용을 누구에게 주는가.

세션 상세는 소유자와 공유·열람으로 읽는 사람에게 통째로 가고, 허락으로 읽은 읽기는 감사에 남는다.
읽지 못하는 승인자는 제목을 뺀 세션 한 줄과 보류 여부만 받는다. 트레이스와 이벤트는 읽지 못하는
사람에게 본문과 웹 Tool 거절의 `host` 를 빼고, 미리 보기의 줄은 그 사람에게만 열린다. 평가 사례
복사는 대화한 사람의 동의로 세션을 읽으므로 공유가 없어도 되고, 동의가 없으면 세션을 읽지 않는다.

가짜 런타임의 `s1` 은 header 의 세션이고 `other` 는 `someone-else` 의 세션이다. header 는 모든
scope 를 가진 플랫폼 관리자다. 수집 경로로 넣는 이벤트는 `alice` 의 세션 `s1` 이다.
"""

from __future__ import annotations

import ast
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import Request

from tests.helpers.agent_runtime import DeployedAgent, deployed_agent, token_of
from tests.helpers.agent_sleep import in_app, stored
from tests.helpers.agents import agent_fixture
from tests.helpers.auth import as_principal, bearer
from tests.helpers.http import detail_code
from tests.helpers.previews import deployed_preview, plain_spec
from tests.helpers.runtime import (
    ADMIN_FEATURES,
    record_call,
    replace_get,
    session_row,
    with_transcript,
)
from tests.helpers.telemetry import EVENTS, RUN, TRACE, envelope, push_events, run_event
from tests.helpers.telemetry import tool_exec as _tool
from tests.helpers.telemetry import turn_end as _end
from tests.test_agent_session_access import REASON, T0, Clock
from toolgent.auth import rbac
from toolgent.services.agent_runtime import APPROVER_HEADER
from toolgent.services.session_readers import (
    BY_INSPECTION,
    BY_SHARE,
    INSPECT_LIFETIME,
    NO_ACCESS,
    OWN,
    SHARE_LIFETIME,
)
from toolgent.store.agent_session_access import AGENT_SESSION_ACCESS
from toolgent.store.agents import Agent

SECRET = "환불 계좌는 110-123-456789 다"
# 런타임 세션 상세의 내용이다. 메시지 요약, 전사, 그리고 플랫폼이 모르는 칸이다
CONTENT: dict[str, Any] = {
    "messages": [{"role": "user", "content": SECRET}],
    "transcript": {"items": [{"kind": "user", "text": SECRET}], "limit": 500},
    "summary": SECRET,
}


@pytest.fixture
def agent(client, fake_clusters, mongo) -> DeployedAgent:
    deployed = deployed_agent(client, fake_clusters, mongo, features=ADMIN_FEATURES)
    _sessions_with_content(deployed.runtime)
    return deployed


@pytest.fixture
def clock(client, monkeypatch) -> Clock:
    return Clock(client.app.state.session_readers, monkeypatch)


def _sessions_with_content(runtime, owners: dict[str, str] | None = None) -> None:
    """세션 상세가 내용과 보류 여부, 다시 읽을 간격을 싣게 바꾼다. owners 는 세션마다 런타임이 대는
    소유자를 바꾼다."""

    async def session(sid: str, request: Request):
        record_call(runtime, request)
        owner = (owners or {}).get(sid, "someone-else" if sid == "other" else "header")
        return {"session": session_row(sid, owner), **CONTENT, "pending": True, "poll_seconds": 3}

    replace_get(runtime, "/sessions/{sid}", session)


def _url(agent: DeployedAgent, sid: str, tail: str = "") -> str:
    return f"{agent.url}/sessions/{sid}{tail}"


def _audited(mongo) -> list[str]:
    """감사에 남은 읽기다. 거절된 읽기(403)는 늘 남으므로 세지 않는다."""
    rows = mongo["audit_events"].find({"result": "ok"}).sort("ts", 1)
    return [e["action"] for e in rows]


def _whole(detail: dict[str, Any]) -> bool:
    return detail["messages"] == CONTENT["messages"] and detail["transcript"] is not None


def _metadata_only(detail: dict[str, Any]) -> None:
    """읽지 못하는 승인자의 답이다. 세션 한 줄은 제목 없이 오고 보류 여부와 간격만 남는다."""
    row = detail["session"]
    assert (row["access"], row["title"], row["access_until"]) == (NO_ACCESS, None, None)
    assert row["turns"] == 1 and row["user_sub"] == "someone-else"
    assert (detail["messages"], detail["transcript"]) == ([], None)
    assert (detail["pending"], detail["poll_seconds"]) == (True, 3)
    assert (detail["share"], detail["inspections"]) == (None, [])
    assert "summary" not in detail


def test_a_detail_is_whole_for_its_readers_and_metadata_for_other_approvers(client, agent, mongo):
    """소유자는 통째로 받고 감사에 남지 않는다. 승인자는 공유 전에 메타데이터만, 공유 뒤에는
    통째로 받고 그 읽기마다 감사 한 줄과 읽은 사람이 남는다. 가벼운 읽기도 같다. 승인자가 아닌
    사람에게 남의 세션은 403 이다."""
    mongo["audit_events"].delete_many({})
    with as_principal(client, "someone-else", rbac.VIEWER):
        mine = client.get(_url(agent, "other")).json()
    assert mine["session"]["access"] == OWN and _whole(mine)
    with as_principal(client, "dev", rbac.DEVELOPER, name="개발자"):
        _metadata_only(client.get(_url(agent, "other")).json())
        _metadata_only(client.get(_url(agent, "other"), params={"view": "progress"}).json())
    with as_principal(client, "viewer", rbac.VIEWER):
        assert detail_code(client.get(_url(agent, "other"))) == (403, "not_session_owner")
    assert _audited(mongo) == []

    with as_principal(client, "someone-else", rbac.VIEWER):
        assert client.put(_url(agent, "other", "/share")).status_code == 200
    mongo["audit_events"].delete_many({})
    with as_principal(client, "dev", rbac.DEVELOPER, name="개발자"):
        shared = client.get(_url(agent, "other")).json()
        progress = client.get(_url(agent, "other"), params={"view": "progress"}).json()
    assert shared["session"]["access"] == BY_SHARE and _whole(shared)
    assert shared["session"]["title"] == "환불 문의" and shared["summary"] == SECRET
    assert progress["session"]["access"] == BY_SHARE
    # 공유와 열람 기록은 소유자의 것이다
    assert (shared["share"], shared["inspections"]) == (None, [])
    with as_principal(client, "viewer", rbac.VIEWER):
        assert detail_code(client.get(_url(agent, "other"))) == (403, "not_session_owner")
    assert _audited(mongo) == ["get_agent_session", "get_agent_session"]
    [row] = mongo[AGENT_SESSION_ACCESS].find({"kind": "share"})
    assert [(r["sub"], r["name"]) for r in row["read_by"]] == [("dev", "개발자")]

    # 소유자의 읽기는 공유가 열려 있어도 감사에 남지 않는다
    client.get(_url(agent, "s1"))
    with as_principal(client, "someone-else", rbac.VIEWER):
        client.get(_url(agent, "other"))
    assert len(_audited(mongo)) == 2


def test_an_ownerless_session_is_metadata_for_approvers_and_closed_to_others(client, agent):
    _sessions_with_content(agent.runtime, {"s1": ""})
    detail = client.get(_url(agent, "s1")).json()
    assert (detail["session"]["access"], detail["session"]["title"]) == (NO_ACCESS, None)
    with as_principal(client, "viewer", rbac.VIEWER):
        assert detail_code(client.get(_url(agent, "s1"))) == (403, "not_session_owner")


def test_a_share_and_an_inspection_open_the_conversation_until_they_end(
    client, agent, mongo, clock
):
    """공유는 7일, 열람은 연 사람에게 1시간 동안 내용을 연다. 끝나면 TTL 이 줄을 지우기 전에도
    메타데이터만 남는다. 열람은 scope 를 읽을 때마다 다시 보므로 `agent:inspect` 를 잃은 관리자는
    승인자로서 메타데이터만 받는다."""
    with as_principal(client, "someone-else", rbac.VIEWER):
        assert client.put(_url(agent, "other", "/share")).status_code == 200
    with as_principal(client, "dev", rbac.DEVELOPER):
        until = client.get(_url(agent, "other")).json()["session"]["access_until"]
        clock.forward(SHARE_LIFETIME - timedelta(seconds=1))
        assert _whole(client.get(_url(agent, "other")).json())
        clock.forward(timedelta(seconds=1))
        _metadata_only(client.get(_url(agent, "other")).json())
    assert datetime.fromisoformat(until).replace(tzinfo=None) == T0 + SHARE_LIFETIME
    with as_principal(client, "someone-else", rbac.VIEWER):
        assert client.delete(_url(agent, "other", "/share")).status_code == 404

    with as_principal(client, "carol", rbac.TENANT_ADMIN):
        r = client.post(_url(agent, "other", "/inspect"), json={"reason": REASON})
        assert r.status_code == 201, r.text
        opened = client.get(_url(agent, "other")).json()
        assert opened["session"]["access"] == BY_INSPECTION and _whole(opened)
        assert opened["session"]["access_until"] == r.json()["expires_at"]
    with as_principal(client, "carol", rbac.DEVELOPER):
        _metadata_only(client.get(_url(agent, "other")).json())
    with as_principal(client, "carol", rbac.VIEWER):
        assert detail_code(client.get(_url(agent, "other"))) == (403, "not_session_owner")
    clock.forward(INSPECT_LIFETIME)
    with as_principal(client, "carol", rbac.TENANT_ADMIN):
        _metadata_only(client.get(_url(agent, "other")).json())


def test_a_second_inspection_adds_its_own_row(client, agent, mongo, clock):
    """열람은 열 때마다 한 줄이다. 허락의 끝은 그 사람의 열린 열람 가운데 가장 늦은 끝이다."""
    url = _url(agent, "other", "/inspect")
    with as_principal(client, "carol", rbac.TENANT_ADMIN):
        first = client.post(url, json={"reason": REASON}).json()
        clock.forward(timedelta(minutes=30))
        second = client.post(url, json={"reason": REASON}).json()
        detail = client.get(_url(agent, "other")).json()
    assert mongo[AGENT_SESSION_ACCESS].count_documents({"kind": "inspect"}) == 2
    assert first["expires_at"] < second["expires_at"] == detail["session"]["access_until"]
    with as_principal(client, "someone-else", rbac.VIEWER):
        mine = client.get(_url(agent, "other")).json()
    assert len(mine["inspections"]) == 2


def test_lists_drop_the_title_of_sessions_the_caller_cannot_read(client, agent):
    """승인자의 전체 목록에서 읽지 못하는 세션의 줄은 제목이 없다. 자기 목록의 줄은 그대로다."""
    listed = client.get(f"{agent.url}/sessions", params={"all_users": True}).json()["sessions"]
    [row] = listed
    assert (row["user_sub"], row["access"], row["title"]) == ("anyone", NO_ACCESS, None)
    [own] = client.get(f"{agent.url}/sessions").json()["sessions"]
    assert (own["access"], own["title"]) == (OWN, "환불 문의")


def test_a_title_search_over_every_users_sessions_is_refused_before_the_runtime(client, agent):
    before = len(agent.runtime.state.calls)
    r = client.get(f"{agent.url}/sessions", params={"all_users": True, "q": "환불"})
    assert detail_code(r) == (422, "invalid_value") and r.json()["detail"]["field"] == "q"
    assert len(agent.runtime.state.calls) == before


def test_reading_the_pending_call_of_another_persons_session_is_audited(client, agent, mongo):
    """보류 승인 요청은 그 세션의 소유자가 아닌 사람의 읽기만 감사에 남는다."""
    mongo["audit_events"].delete_many({})
    assert client.get(_url(agent, "s1", "/pending")).status_code == 200
    assert _audited(mongo) == []
    r = client.get(_url(agent, "other", "/pending"))
    assert r.status_code == 200 and r.json()["remember_options"] is None
    assert _audited(mongo) == ["get_agent_pending"]
    with as_principal(client, "viewer", rbac.VIEWER):
        assert detail_code(client.get(_url(agent, "other", "/pending"))) == (
            403,
            "not_session_owner",
        )


def test_an_approver_off_the_edit_list_reads_and_decides_only_their_own(client, agent, mongo):
    """승인자는 `agent:approve` 와 그 Agent 의 manage 를 함께 가진 사람이다 (P91 5.5절). 편집
    목록이 다른 사람만 이름 대면 developer 에게 남의 세션의 상세와 보류 요청과 결정이 403 이고,
    열린 공유도 읽지 못한다. 이름 댄 developer 는 다시 승인자라 공유로 읽는다."""
    with as_principal(client, "someone-else", rbac.VIEWER):
        assert client.put(_url(agent, "other", "/share")).status_code == 200
    mongo["agents"].update_one({"_id": agent.id}, {"$set": {"access.manage.people": ["boss"]}})
    refused = (403, "not_session_owner")
    with as_principal(client, "dev", rbac.DEVELOPER):
        assert detail_code(client.get(_url(agent, "other"))) == refused
        assert detail_code(client.get(_url(agent, "other", "/pending"))) == refused
        decided = client.post(
            _url(agent, "other", "/decisions"), json={"decisions": [{"type": "approve"}]}
        )
        assert detail_code(decided) == refused
    with as_principal(client, "boss", rbac.DEVELOPER):
        shared = client.get(_url(agent, "other")).json()
    assert shared["session"]["access"] == BY_SHARE and _whole(shared)


# -- 트레이스와 이벤트 ----------------------------------------------------------------------------


def _with_bodies(at: float = 0.0, **fields: Any) -> list[dict[str, Any]]:
    """본문이 있는 실행 하나다. Tool 의 인자와 답의 글은 수집 경로가 body 로 옮긴다."""
    return [
        run_event("turn_start", at, span_id=RUN, message=SECRET, **fields),
        _tool(at + 1, "c000000000000001", args={"account": SECRET}, **fields),
        run_event("web_guard", at + 1.5, code="url_blocked", host="mail.example.com", **fields),
        _end(at + 2, "done", 2000.0, text=SECRET, **fields),
    ]


def _body_rows(events: list[dict[str, Any]]) -> list[tuple[str, bool, bool]]:
    """(이벤트, 본문이 있다, 본문을 뺐다). 웹 Tool 거절은 host 가 있는지를 본문 자리에 둔다."""
    out = []
    for e in sorted(events, key=lambda e: e["ts"]):
        shown = "host" in e["data"] if e["event"] == "web_guard" else bool(e.get("body"))
        out.append((e["event"], shown, e.get("body_hidden", False)))
    return out


def _span_bodies(trace: dict[str, Any]) -> list[bool]:
    spans = [trace["root"], *trace["spans"][1:]]
    return [
        *(bool(s.get("body")) for s in spans),
        *("host" in p["attributes"] for p in trace["points"]),
    ]


HIDDEN = [
    ("turn_start", False, True),
    ("tool_exec", False, True),
    ("web_guard", False, False),
    ("turn_end", False, True),
]
SHOWN = [
    ("turn_start", True, False),
    ("tool_exec", True, False),
    ("web_guard", True, False),
    ("turn_end", True, False),
]


def test_a_trace_and_events_keep_their_bodies_for_the_people_who_read_the_conversation(
    client, fake_clusters, mongo
):
    """승인자라도 대화를 읽지 못하면 본문 없이 `bodies_hidden`·`body_hidden` 을 받고 웹 Tool 거절의
    host 도 빠진다. 소유자는 본문을 받는다. 공유가 열리면 승인자도 받고, 트레이스와 이벤트 목록의
    그 읽기는 요청마다 감사 한 줄이다. 경로에 세션이 없는 트레이스의 행은 그 세션을 이름으로
    단다."""
    agent = deployed_agent(client, fake_clusters, mongo)
    push_events(client, agent, _with_bodies())
    mongo["audit_events"].delete_many({})

    trace = client.get(f"{agent.url}/traces/{TRACE}").json()
    assert trace["bodies_hidden"] is True and not any(_span_bodies(trace))
    assert _body_rows(client.get(f"{agent.url}/events").json()) == HIDDEN
    with as_principal(client, "alice", rbac.DEVELOPER):
        trace = client.get(f"{agent.url}/traces/{TRACE}").json()
        assert trace["bodies_hidden"] is False and all(_span_bodies(trace))
        assert _body_rows(client.get(f"{agent.url}/events").json()) == SHOWN
    assert _audited(mongo) == []

    doc = stored(client, agent.id)
    in_app(client, client.app.state.session_readers.share, doc, "s1", "alice")
    trace = client.get(f"{agent.url}/traces/{TRACE}").json()
    assert trace["bodies_hidden"] is False and all(_span_bodies(trace))
    assert _body_rows(client.get(f"{agent.url}/events").json()) == SHOWN
    assert _audited(mongo) == ["get_agent_trace", "list_agent_events"]
    trace_row = mongo["audit_events"].find_one({"action": "get_agent_trace"})
    assert (trace_row["resource_id"], trace_row["path_params"]["trace_id"]) == ("s1", TRACE)
    [row] = mongo[AGENT_SESSION_ACCESS].find()
    assert [r["sub"] for r in row["read_by"]] == ["header"]


def test_a_decision_row_belongs_to_the_conversation_not_to_its_decider(
    client, fake_clusters, mongo, clock
):
    """결정 줄의 `user_sub` 는 결정한 사람이고 대화의 소유자는 `owner_sub` 다. 소유자와 공유로 읽는
    승인자는 그 본문을 받고, 공유가 끝난 뒤의 결정자는 받지 못한다. 결정 줄이 세션의 소유자를
    바꾸지도 않으므로 공유로 읽는 사람은 다른 줄의 본문도 받는다."""
    agent = deployed_agent(client, fake_clusters, mongo)
    decision = run_event(
        "decision", 1.8, user_sub="dev", owner_sub="alice", decisions=["reject"], message=[SECRET]
    )
    push_events(client, agent, [*_with_bodies(), decision])
    readers = client.app.state.session_readers
    in_app(client, readers.share, stored(client, agent.id), "s1", "alice")

    def rows() -> list[tuple[str, bool, bool]]:
        return _body_rows(client.get(f"{agent.url}/events").json())

    decided = [("decision", True, False)]
    with as_principal(client, "alice", rbac.DEVELOPER):
        assert rows() == [*SHOWN[:3], *decided, SHOWN[3]]
    assert rows() == [*SHOWN[:3], *decided, SHOWN[3]]
    clock.forward(SHARE_LIFETIME)
    with as_principal(client, "dev", rbac.DEVELOPER):
        assert rows() == [*HIDDEN[:3], ("decision", False, True), HIDDEN[3]]


def test_the_rows_of_a_preview_open_only_to_their_person(client, fake_clusters, mongo):
    """미리 보기의 줄은 같은 세션 id 의 공유로도 열리지 않는다."""
    agent = deployed_agent(client, fake_clusters, mongo, runtime=False, spec=plain_spec)
    preview = deployed_preview(client, agent)
    pushed = envelope(preview.deployed_revision, _with_bodies())
    r = client.post(EVENTS, json=pushed, headers=bearer(token_of(agent.fake, preview)))
    assert r.status_code == 200 and not r.json()["rejected"], r.text
    in_app(client, client.app.state.session_readers.share, stored(client, agent.id), "s1", "alice")

    trace = client.get(f"{agent.url}/traces/{TRACE}").json()
    assert trace["preview_id"] == preview.id and trace["bodies_hidden"] is True
    assert _body_rows(client.get(f"{agent.url}/events").json()) == HIDDEN
    with as_principal(client, "alice", rbac.DEVELOPER):
        assert client.get(f"{agent.url}/traces/{TRACE}").json()["bodies_hidden"] is False
        assert _body_rows(client.get(f"{agent.url}/events").json()) == SHOWN
    assert mongo["audit_events"].count_documents({"action": "get_agent_trace"}) == 0


def test_a_deleted_session_loses_its_grants(client, fake_clusters, mongo):
    """런타임이 세션을 지웠다고 알리면 그 세션의 공유와 열람이 사라진다. 다른 세션의 것은
    남는다."""
    agent = deployed_agent(client, fake_clusters, mongo)
    doc: Agent = stored(client, agent.id)
    readers = client.app.state.session_readers
    in_app(client, readers.share, doc, "s1", "alice")
    in_app(client, readers.share, doc, "s2", "alice")
    in_app(
        client,
        readers.inspect,
        doc,
        "s1",
        "alice",
        reader_sub="carol",
        reader_name="",
        reason=REASON,
    )
    push_events(client, agent, [run_event("session_deleted", 1.0, trace_id=None, turn_id=None)])
    assert [r["session_id"] for r in mongo[AGENT_SESSION_ACCESS].find()] == ["s2"]


# -- 평가 사례 복사 ---------------------------------------------------------------------------

TURN_ID = agent_fixture("chat/turn.json")["events"]["done"]["turn_id"]
TRANSCRIPT: list[dict[str, Any]] = [
    {"kind": "user", "text": "환불 결과를 알려 줄 수 있어?"},
    {"kind": "assistant", "text": "내일 안내하겠습니다.", "streaming": False},
    {"kind": "done", "turn": 1, "tool_calls": 0, "turn_id": TURN_ID, "usage": {}},
]


def test_a_rated_turn_is_copied_with_consent_and_without_a_share(client, fake_clusters, mongo):
    """동의가 그 턴을 읽게 하므로 대화를 읽지 못하는 승인자도 복사한다. 동의가 없으면 세션을
    읽기 전에 409 다."""
    agent = deployed_agent(client, fake_clusters, mongo)
    with_transcript(agent.runtime, TRANSCRIPT)
    grader = {"provider": "local-stub", "model": "stub"}
    r = client.post(f"{agent.url}/evaluation-sets", json={"name": "복사본", "grader": grader})
    set_id = r.json()["id"]
    url = f"{agent.url}/evaluation-sets/{set_id}/cases/from-turn"
    feedback = f"{agent.url}/sessions/s1/turns/{TURN_ID}/feedback"
    calls = agent.runtime.state.calls

    def session_reads() -> int:
        return sum(1 for c in calls if c["path"] == "/sessions/s1")

    assert client.put(feedback, json={"rating": "up"}).status_code == 200
    before = session_reads()
    with as_principal(client, "dev", rbac.DEVELOPER):
        assert detail_code(client.post(url, json={"session_id": "s1", "turn_id": TURN_ID})) == (
            409,
            "evaluation_consent_missing",
        )
    assert session_reads() == before

    r = client.put(feedback, json={"rating": "up", "evaluation_use": True})
    assert r.status_code == 200
    with as_principal(client, "dev", rbac.DEVELOPER):
        assert client.get(_url(agent, "s1")).json()["session"]["access"] == NO_ACCESS
        r = client.post(url, json={"session_id": "s1", "turn_id": TURN_ID})
    assert r.status_code == 200, r.text
    assert r.json()["content"]["messages"] == ["환불 결과를 알려 줄 수 있어?"]
    assert calls[-1]["headers"][APPROVER_HEADER.lower()] == "1"
    assert mongo[AGENT_SESSION_ACCESS].count_documents({}) == 0


# -- 런타임 세션을 읽는 곳 --------------------------------------------------------------------

TOOLGENT = Path(__file__).resolve().parents[1] / "toolgent"
# 런타임의 세션 상세와 보류 요청을 읽는 곳이다. 플랫폼의 길에서는 런타임이 소유자를 보지 않으므로,
# 새로 읽는 곳은 누가 내용을 받는지 정하는 길(`readable_session`, `read_pending`)을 거쳐야 한다
SESSION_READERS = {
    ("api/_agent_proxy.py", "runtime_session", "session"),
    ("api/_agent_proxy.py", "session_owner_sub", "session"),
    ("api/agents.py", "read_pending", "pending"),
    ("services/agent_call_runs.py", "AgentCallRuns._transcript", "session"),
    ("services/runs/watch.py", "RunWatchWorker._settle", "session"),
}
# 그 읽기를 감싼 도우미를 부르는 곳이다. 승인자 헤더(`approver=True`)로 남의 세션을 읽는 새 라우트가
# 생기면 여기서 걸린다
WRAPPERS = frozenset({"runtime_session", "owned_session", "read_pending"})
WRAPPER_CALLERS = {
    ("api/_agent_proxy.py", "owned_session", "runtime_session"),
    ("api/_agent_proxy.py", "readable_session", "runtime_session"),
    ("api/agent_evaluation.py", "copy_rated_turn", "runtime_session"),
    ("api/agent_feedback.py", "put_turn_feedback", "owned_session"),
    ("api/agent_preview.py", "get_agent_preview_session", "owned_session"),
    # 닫힌 세션인지(`status`)만 보고 내용은 돌려주지 않는다
    ("api/agents.py", "_run_not_waiting", "owned_session"),
    ("api/agents.py", "decision_answer", "read_pending"),
    ("api/agents.py", "pending_of", "read_pending"),
}


class _SessionReads(ast.NodeVisitor):
    """런타임의 세션 읽기(`.proxy.session(`, `.proxy.pending(`)와 그 도우미(`WRAPPERS`)를 부르는
    함수의 이름(클래스와 바깥 함수 포함)이다."""

    def __init__(self, path: str) -> None:
        self.path = path
        self.scope: list[str] = []
        self.proxy: set[tuple[str, str, str]] = set()
        self.wrappers: set[tuple[str, str, str]] = set()

    def _enter(self, node: ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        self.scope.append(node.name)
        self.generic_visit(node)
        self.scope.pop()

    visit_ClassDef = visit_FunctionDef = visit_AsyncFunctionDef = _enter

    def visit_Call(self, node: ast.Call) -> None:
        func = node.func
        where = (self.path, ".".join(self.scope))
        if (
            isinstance(func, ast.Attribute)
            and func.attr in {"session", "pending"}
            and isinstance(func.value, ast.Attribute)
            and func.value.attr == "proxy"
        ):
            self.proxy.add((*where, func.attr))
        if isinstance(func, ast.Name) and func.id in WRAPPERS:
            self.wrappers.add((*where, func.id))
        self.generic_visit(node)


def test_the_runtime_session_is_read_only_where_its_readers_are_decided():
    proxy: set[tuple[str, str, str]] = set()
    wrappers: set[tuple[str, str, str]] = set()
    for path in sorted(TOOLGENT.rglob("*.py")):
        reads = _SessionReads(path.relative_to(TOOLGENT).as_posix())
        reads.visit(ast.parse(path.read_text(encoding="utf-8")))
        proxy |= reads.proxy
        wrappers |= reads.wrappers
    assert proxy == SESSION_READERS
    assert wrappers == WRAPPER_CALLERS
