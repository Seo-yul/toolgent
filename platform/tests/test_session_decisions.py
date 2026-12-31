"""P90 A3: 남의 세션을 승인하는 사람이 받는 것과 보내는 것.

결정 라우트는 대기 요청을 먼저 읽는다. 그 요청의 `user_sub` 인 사람만 통째의 스트림을 받고, 다른
결정자는 `interrupt` 통째, `done` 의 번호와 사용량, `error` 의 번호와 코드만 받는다. keepalive
주석과 응답 헤더는 그대로 지나가고, 클라이언트가 떠나면 런타임 스트림도 닫힌다. 대화를 읽지 못하는
승인자는 승인과 글 없는 거절만 보내고, 그 밖의 결정은 런타임을 부르기 전에 403 이다.

가짜 런타임의 `s1` 은 header 의 세션이고 `other` 는 `someone-else` 의 세션이다. header 는 모든
scope 를 가진 플랫폼 관리자다.
"""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any

import pytest
from fastapi import Request
from fastapi.responses import StreamingResponse

from tests.helpers.agent_runtime import DeployedAgent, deployed_agent
from tests.helpers.auth import as_principal
from tests.helpers.http import detail_code
from tests.helpers.runtime import (
    drop_route,
    record_call,
    replace_get,
    runtime_refusal,
    session_row,
    sse,
)
from tests.helpers.source import AGENT_RUNTIME, read_source
from toolgent.api._agent_proxy import REDUCED_EVENTS, reduced_event, reduced_sse
from toolgent.auth import rbac
from toolgent.services.agent_runtime import ProxyResponse

SECRET = "환불 계좌는 110-123-456789 다"
TRACE = "4bf92f3577b34da6a3ce929d0e0e4736"
INTERRUPT = {
    "action_requests": [{"name": "SendMail", "args": {"to": "ops@example.com"}}],
    "review_configs": [{"action_name": "SendMail", "allowed_decisions": ["approve", "reject"]}],
}
DONE = {
    "session_id": "other",
    "turn": 2,
    "turn_id": "t2",
    "trace_id": TRACE,
    "usage": {"total_tokens": 9},
    "tool_calls": 1,
    "text": SECRET,
    "attachments_received": 0,
    "structured_response": {"note": SECRET},
}
ERROR = {
    "session_id": "other",
    "turn_id": "t2",
    "trace_id": TRACE,
    "code": "model_error",
    "message": SECRET,
}
# 런타임의 결정 스트림이다. 한 턴이 이 모든 것을 내지는 않지만 줄이기는 이벤트마다 따로 본다
STREAM = [
    ": keepalive\n\n",
    sse("token", {"text": SECRET}),
    sse("tool_result", {"id": "c1", "name": "Lookup", "content": SECRET}),
    sse("interrupt", INTERRUPT),
    ": keepalive\n\n",
    sse("done", DONE),
    sse("error", ERROR),
    sse("a_future_event", {"text": SECRET}),
]


@pytest.fixture
def agent(client, fake_clusters, mongo) -> DeployedAgent:
    deployed = deployed_agent(client, fake_clusters, mongo)
    _streaming_decisions(deployed.runtime)
    return deployed


def _streaming_decisions(runtime) -> None:
    """결정이 `STREAM` 을 내게 바꾼다. 고친 인자의 b 가 666 이면 스트림 전에 거절한다."""

    async def decisions(sid: str, request: Request):
        body = await request.json()
        record_call(runtime, request, body=body)
        edited = body["decisions"][0].get("edited_action") or {}
        if edited.get("args", {}).get("b") == 666:
            return runtime_refusal(422, "guardrail_blocked", SECRET, rule="deny_pattern")

        async def events():
            for chunk in STREAM:
                yield chunk

        headers = {"X-Runtime": "fake"}
        return StreamingResponse(events(), media_type="text/event-stream", headers=headers)

    drop_route(runtime, "/sessions/{sid}/decisions")
    runtime.post("/sessions/{sid}/decisions")(decisions)


def _decide(client, agent: DeployedAgent, sid: str, *decisions: dict[str, Any]):
    return client.post(f"{agent.url}/sessions/{sid}/decisions", json={"decisions": list(decisions)})


def _blocks(text: str) -> list[tuple[str, Any]]:
    """응답의 블록을 (이벤트, 데이터)로 읽는다. 주석은 (":", 글)이다."""
    out: list[tuple[str, Any]] = []
    for block in filter(None, text.split("\n\n")):
        if block.startswith(":"):
            out.append((":", block))
            continue
        fields = dict(line.split(": ", 1) for line in block.splitlines())
        out.append((fields["event"], json.loads(fields["data"])))
    return out


def _calls(agent: DeployedAgent, before: int) -> list[str]:
    return [c["path"] for c in agent.runtime.state.calls[before:]]


def _share_other(client, agent: DeployedAgent) -> None:
    with as_principal(client, "someone-else", rbac.VIEWER):
        assert client.put(f"{agent.url}/sessions/other/share").status_code == 200


REDUCED = [
    (":", ": keepalive"),
    ("interrupt", INTERRUPT),
    (":", ": keepalive"),
    (
        "done",
        {k: DONE[k] for k in ("session_id", "turn", "turn_id", "trace_id", "usage", "tool_calls")},
    ),
    ("error", {k: ERROR[k] for k in ("session_id", "turn_id", "trace_id", "code")}),
]


def test_the_owner_gets_the_whole_stream_and_another_approver_the_reduced_one(client, agent):
    """승인은 대화를 읽지 못해도 된다. 통째의 스트림은 대기 요청의 사람에게만 간다."""
    whole = _decide(client, agent, "s1", {"type": "approve"})
    assert whole.status_code == 200 and whole.text == "".join(STREAM)

    before = len(agent.runtime.state.calls)
    r = _decide(client, agent, "other", {"type": "approve"})
    assert r.status_code == 200, r.text
    assert _blocks(r.text) == REDUCED and SECRET not in r.text
    assert r.headers["x-runtime"] == "fake"
    assert r.headers["content-type"].startswith("text/event-stream")
    assert _calls(agent, before) == ["/sessions/other/pending", "/sessions/other/decisions"]
    # 글 없는 거절도 입력이 아니다
    r = _decide(client, agent, "other", {"type": "reject"})
    assert r.status_code == 200 and _blocks(r.text) == REDUCED


@pytest.mark.parametrize(
    "decision",
    [
        {"type": "reject", "message": "다른 주소로 보내"},
        {"type": "reject", "message": ""},
        {"type": "edit", "edited_action": {"name": "Divide", "args": {"a": 1, "b": 2}}},
        {"type": "respond", "message": "그냥 답해"},
    ],
)
def test_input_from_an_approver_who_cannot_read_is_refused_before_the_runtime(
    client, agent, decision
):
    before = len(agent.runtime.state.calls)
    r = _decide(client, agent, "other", decision)
    assert detail_code(r) == (403, "not_session_owner")
    assert _calls(agent, before) == ["/sessions/other/pending"]


def test_a_reader_by_share_sends_input_and_still_gets_the_reduced_stream(client, agent):
    _share_other(client, agent)
    r = _decide(client, agent, "other", {"type": "reject", "message": "다른 주소로 보내"})
    assert r.status_code == 200 and _blocks(r.text) == REDUCED
    sent = agent.runtime.state.calls[-1]
    assert sent["body"]["decisions"] == [{"type": "reject", "message": "다른 주소로 보내"}]


def test_a_refusal_before_the_stream_keeps_only_its_code_and_detail(client, agent):
    """스트림 전의 거절은 줄인 쪽에서 code 와 detail 만 남는다. 소유자는 거절을 그대로 받는다."""
    _share_other(client, agent)
    edit = {"type": "edit", "edited_action": {"name": "Divide", "args": {"a": 1, "b": 666}}}
    reduced = _decide(client, agent, "other", edit)
    assert reduced.status_code == 422
    assert reduced.json()["detail"] == {"code": "guardrail_blocked", "detail": SECRET}
    whole = _decide(client, agent, "s1", edit)
    assert whole.status_code == 422 and whole.json()["detail"]["rule"] == "deny_pattern"


def test_a_viewer_cannot_decide_on_another_persons_session(client, agent):
    before = len(agent.runtime.state.calls)
    with as_principal(client, "viewer", rbac.VIEWER):
        r = _decide(client, agent, "other", {"type": "approve"})
    assert detail_code(r) == (403, "not_session_owner")
    assert _calls(agent, before) == ["/sessions/other/pending"]


def test_a_decision_with_nothing_waiting_answers_not_pending(client, agent):
    """대기 요청 읽기의 404 not_pending 은 결정 경로에서 런타임의 결정과 같은 409 다."""

    async def nothing_waits(sid: str, request: Request):
        record_call(agent.runtime, request)
        return runtime_refusal(404, "not_pending", "승인 대기 중인 세션이 아니다")

    drop_route(agent.runtime, "/sessions/{sid}/pending")
    agent.runtime.get("/sessions/{sid}/pending")(nothing_waits)
    assert detail_code(_decide(client, agent, "s1", {"type": "approve"})) == (409, "not_pending")


def test_a_decision_on_a_closed_session_answers_session_closed(client, agent):
    """닫힌 세션(TTL 이 지난 것 포함)의 대기 요청 읽기도 404 not_pending 이다. 결정은 런타임의
    결정과 같은 410 session_closed 이고, 소유자도 승인자도 아니면 403 not_session_owner 다."""

    async def nothing_waits(sid: str, request: Request):
        return runtime_refusal(404, "not_pending", "승인 대기 중인 세션이 아니다")

    async def closed(sid: str, request: Request):
        owner = "someone-else" if sid == "other" else "header"
        return {"session": {**session_row(sid, owner), "status": "closed"}, "pending": False}

    replace_get(agent.runtime, "/sessions/{sid}/pending", nothing_waits)
    replace_get(agent.runtime, "/sessions/{sid}", closed)
    approve = {"type": "approve"}
    assert detail_code(_decide(client, agent, "s1", approve)) == (410, "session_closed")
    # 승인자는 남의 닫힌 세션에서도 같은 답을 받는다
    assert detail_code(_decide(client, agent, "other", approve)) == (410, "session_closed")
    with as_principal(client, "viewer", rbac.VIEWER):
        assert detail_code(_decide(client, agent, "other", approve)) == (403, "not_session_owner")


def test_the_runtime_stream_closes_when_the_client_leaves():
    closed: list[bool] = []

    async def body():
        try:
            yield b": keepalive\n\n"
            yield sse("token", {"text": SECRET}).encode()
            yield sse("done", DONE).encode()
        finally:
            closed.append(True)

    async def scenario() -> str:
        proxied = ProxyResponse(200, {"content-type": "text/event-stream"}, body())
        response = await reduced_sse(proxied)
        first = await response.body_iterator.__anext__()
        await response.close_body()
        return first

    assert asyncio.run(scenario()) == ": keepalive\n\n"
    assert closed == [True]


# -- 런타임의 이벤트 이름 -----------------------------------------------------------------------


def _runtime_event_names() -> set[str]:
    """`stream.py` 가 이름 붙인 글자 상수와 그 파일이 `signals` 에서 가져온 상수의 값이다."""
    stream = read_source(AGENT_RUNTIME / "stream.py")
    signals = dict(
        re.findall(r'^([A-Z_]+) = "([a-z_]+)"$', read_source(AGENT_RUNTIME / "signals.py"), re.M)
    )
    names = set(re.findall(r'^[A-Z_]+ = "([a-z_]+)"$', stream, re.M))
    names |= {signals[n] for n in re.findall(r"^[A-Z_]+ = signals\.([A-Z_]+)$", stream, re.M)}
    return names


def test_no_field_outside_the_reduction_comes_out_for_any_runtime_event():
    """런타임이 이름 붙인 이벤트마다, 그리고 모르는 이름 하나로 표본을 줄인다. 넘어가는 것은
    `interrupt` 통째와 `done`·`error` 의 정한 칸뿐이다."""
    names = _runtime_event_names()
    assert set(REDUCED_EVENTS) <= names
    sample = {**DONE, **ERROR, "content": SECRET, "args": {"x": SECRET}, "host": "a.example"}
    for name in sorted(names | {"an_unknown_event"}):
        kept = reduced_event(name, dict(sample))
        if name not in REDUCED_EVENTS:
            assert kept is None, name
            continue
        assert kept is not None
        event, data = kept
        allowed = REDUCED_EVENTS[name]
        assert event == name and (allowed is None or set(data) <= allowed), name
    assert set(reduced_event("done", dict(sample))[1]) == REDUCED_EVENTS["done"]
