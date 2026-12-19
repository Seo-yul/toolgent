"""Agent 의 지표·이벤트·턴·트레이스 (P37 11절·12절, D62). 런타임 관측이라 비서 도구가 아니다.

- 지표(`agent:read`): 런타임의 지금 상태와, 창 안의 모든 레플리카를 이벤트 저장소와 원장에서 센 수다
- 이벤트(`audit:read`): 다른 사람의 `user_sub` 가 보이므로 감사 읽기 scope 다. 답변 피드백은
  `agent:approve` 만 본다. 피드백은 같은 목록의 `turn_start` 와 이으면 누가 어떤 평가를 남겼는지
  드러나기 때문이다. 본문은 그 줄의 대화를 읽는 사람, 곧 소유자(`owner_sub`, 없으면 `user_sub`)와
  공유·열람으로 읽는 사람만 본다(P90 5.2절). 허락으로 본문을 받은 줄이 있으면 그 읽기는 감사에
  남는다. 미리 보기의 줄은 그 사람만 본다
- 턴과 트레이스(`agent:read`): 세션 소유자나 `agent:approve` 만 본다. 소유자는 그 세션(실행)의
  `turn_start` 가 실은 `user_sub` 이다. 아직 정할 수 없으면(turn_start 가 오기 전이거나 보관이
  지났다) `agent:approve` 가 아닌 사람에게는 404 다. 막 끝난 턴을 여는 트레이스 창이 그 404 를 보고
  다시 읽는다. 턴은 내용이 없다. 트레이스의 본문은 그 대화를 읽는 사람만 받고 허락으로 읽으면
  감사에 남는다. 나머지 approver 는 본문 없이 `bodies_hidden` 을 받는다(P90 5.6절). 미리 보기의
  트레이스는 허락으로 열리지 않는다

여기서 `agent:approve` 는 승인자(`is_approver`)다. 그 scope 와 그 Agent 의 manage 를 함께 가진
사람이다 (P91 5.5절).
"""

from __future__ import annotations

from collections import defaultdict
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request

from toolgent.api._agent_proxy import (
    get_agent_or_404,
    is_approver,
    not_session_owner,
    read_by_grant,
)
from toolgent.api._common import not_found
from toolgent.api.agents import READ, Agents, EnabledRuns, Readers, Service, Traces
from toolgent.api.audit import parse_ts
from toolgent.api.deps import Tenant, User, require_scope
from toolgent.api.schemas import ERROR_RESPONSES
from toolgent.api.schemas.agent_telemetry import (
    AgentEventOut,
    AgentMetricsOut,
    AgentTraceOut,
    AgentTurnsOut,
    MetricsWindow,
)
from toolgent.api.usage import Tz, checked_zone
from toolgent.auth.principal import Principal
from toolgent.services.runs.service import RunService
from toolgent.services.session_readers import (
    NO_ACCESS,
    OWN,
    SessionReaders,
    SessionStanding,
)
from toolgent.services.telemetry.agent_metrics import AgentMetrics
from toolgent.services.telemetry.normalize import FEEDBACK_EVENT, PREVIEW_ID_KEY
from toolgent.services.telemetry.traces import AgentTraces, visible_event, without_bodies
from toolgent.store.agent_events import BODY, MongoAgentEventStore
from toolgent.store.agents import Agent, MongoAgentStore

# 턴 목록이 한 세션에서 읽는 부른 실행. 가장 늦게 만든 것부터 이만큼이다
MAX_SESSION_CALLS = 500

router = APIRouter(responses=ERROR_RESPONSES, prefix="/agents", tags=["agents"])


def get_agent_events(request: Request) -> MongoAgentEventStore:
    return request.app.state.agent_events


def get_metrics(request: Request) -> AgentMetrics:
    return request.app.state.agent_metrics


AgentEvents = Annotated[MongoAgentEventStore, Depends(get_agent_events)]
Metrics = Annotated[AgentMetrics, Depends(get_metrics)]


@router.get("/{agent_id}/metrics", response_model=AgentMetricsOut, dependencies=[READ])
async def get_agent_metrics(
    tenant: Tenant,
    store: Agents,
    service: Service,
    metrics: Metrics,
    agent_id: str,
    window: MetricsWindow = "1h",
    tz: Tz = "UTC",
) -> dict[str, Any]:
    """지표. 런타임 몫은 지금 값이고 나머지는 창(1h, 24h) 안의 모든 레플리카의 수다. `cost_daily`
    는 tz 의 날로 자른 30일이다. 같은 (Agent, 창, 시간대)는 15초 기억한다."""
    checked_zone(tz)
    doc = await get_agent_or_404(store, tenant, agent_id)
    return await metrics.read(doc, window=window, tz=tz, runtime=service.proxy.metrics)


@router.get(
    "/{agent_id}/events",
    response_model=list[AgentEventOut],
    response_model_exclude_unset=True,
    dependencies=[Depends(require_scope("audit:read"))],
)
async def list_agent_events(
    request: Request,
    tenant: Tenant,
    user: User,
    store: Agents,
    events: AgentEvents,
    readers: Readers,
    agent_id: str,
    since: str | None = None,
    until: str | None = None,
    event: str | None = None,
    session_id: str | None = None,
    trace_id: str | None = None,
    limit: Annotated[int, Query(ge=1, le=1000)] = 100,
) -> list[dict[str, Any]]:
    """런타임 이벤트 (최신순). 답변 피드백은 `agent:approve` 만 본다. 본문은 그 줄의 대화를 읽는
    사람만 보고, 뺀 줄에는 `body_hidden` 이 붙는다. 허락으로 본문을 받은 줄이 있으면 그 읽기를
    감사에 한 번 남기고, 공유로 읽었으면 그 공유에 읽은 사람을 남긴다."""
    doc = await get_agent_or_404(store, tenant, agent_id)
    approver = is_approver(user, doc)
    rows = await events.query(
        tenant=doc.tenant,
        instance_id=doc.id,
        since=parse_ts(since, "since"),
        until=parse_ts(until, "until"),
        events=(event,) if event else (),
        session_id=session_id,
        trace_id=trace_id,
        hide_events=() if approver else (FEEDBACK_EVENT,),
        limit=limit,
    )
    granted = await _granted_sessions(readers, doc, rows, user)
    out: list[dict[str, Any]] = []
    read: dict[str, SessionStanding] = {}
    for row in rows:
        owner = _event_owner(row)
        standing = granted.get(pair) if (pair := _granted_pair(row, owner, user)) else None
        out.append(visible_event(row, bodies=owner == user.sub or standing is not None))
        if standing is not None and row.get(BODY):
            read[row["session_id"]] = standing
    for session_id, standing in read.items():
        await read_by_grant(request, readers, doc, session_id, standing, user)
    return out


def _event_owner(row: dict[str, Any]) -> str | None:
    """이벤트 한 줄이 속한 대화의 소유자다. 런타임이 소유자를 따로 실은 줄(결정 줄의 `owner_sub`
    는 `data` 에 든다)은 그 값이고, 아니면 `user_sub` 다. 결정 줄의 `user_sub` 는 결정한
    사람이다. 어느 것도 없으면 None 이다."""
    data = row.get("data")
    nested = data.get("owner_sub") if isinstance(data, dict) else None
    for owner in (row.get("owner_sub"), nested, row.get("user_sub")):
        if isinstance(owner, str) and owner:
            return owner
    return None


def _granted_pair(
    row: dict[str, Any], owner: str | None, user: Principal
) -> tuple[str, str] | None:
    """허락으로 읽을 수 있는 줄의 (세션, 소유자)다. 소유자를 모르거나 부른 사람의 줄이거나 미리
    보기의 줄이거나 세션이 없으면 None 이다."""
    sid = row.get("session_id")
    if owner is None or owner == user.sub or row.get(PREVIEW_ID_KEY) or not isinstance(sid, str):
        return None
    return sid, owner


async def _granted_sessions(
    readers: SessionReaders, doc: Agent, rows: list[dict[str, Any]], user: Principal
) -> dict[tuple[str, str], SessionStanding]:
    """이 응답에 든 남의 줄 가운데 부른 사람이 허락으로 읽는 (세션, 소유자)와 그 자격이다. 줄마다
    제 (세션, 소유자)로 보므로 결정 줄이 세션의 소유자를 바꾸지 못한다. 허락은 한 번 읽는다."""
    pairs = {p for row in rows if (p := _granted_pair(row, _event_owner(row), user))}
    standings = await readers.standings_of(doc, pairs, user)
    return {
        (sid, owner): s for (sid, owner), s in standings.items() if s.by_grant and owner is not None
    }


@router.get(
    "/{agent_id}/sessions/{session_id}/turns",
    response_model=AgentTurnsOut,
    dependencies=[READ],
)
async def list_agent_turns(
    tenant: Tenant,
    user: User,
    store: Agents,
    traces: Traces,
    runs: EnabledRuns,
    agent_id: str,
    session_id: str,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> dict[str, Any]:
    """세션의 턴 시도(최신부터)와 그 실행, 토큰과 금액. 턴이 다른 Agent 를 불렀으면 그 실행들이
    `calls` 다(P46 6.5절). 소유자나 `agent:approve` 만 본다. 소유자를 아직 정할 수 없으면
    approver 가 아닌 사람에게는 404 다."""
    doc = await get_agent_or_404(store, tenant, agent_id)
    if not is_approver(user, doc):
        owner = await traces.owner(doc, session_id)
        _check_owner(owner, user, f"session {session_id} has no turns yet")
    turns = await traces.turns(doc, session_id, limit=limit)
    calls = await _turn_calls(runs, traces, store, doc, session_id) if runs and turns else {}
    return {"turns": [{**t, "calls": calls.get(t["turn_id"], [])} for t in turns]}


async def _turn_calls(
    runs: RunService, traces: AgentTraces, store: MongoAgentStore, doc: Agent, session_id: str
) -> dict[str, list[dict[str, Any]]]:
    """세션의 턴(id)마다 그 턴이 부른 실행이다. 만든 차례다. 호출받은 Agent 는 부른 Agent 와 같은
    테넌트에 있다. 부른 턴을 보는 사람은 그 실행의 상태와 원장 몫을 본다."""
    called = await runs.runs.called_from_session(
        doc.tenant, doc.acting_id, session_id, limit=MAX_SESSION_CALLS
    )
    usage = await traces.call_usage(doc.tenant, called)
    names: dict[str, str | None] = {}
    for agent_id in {r.agent_id for r in called}:
        agent = await store.get(agent_id, tenant=doc.tenant)
        names[agent_id] = agent.name if agent is not None else None
    out: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for run in reversed(called):
        caller = run.caller
        if caller is None or caller.turn_id is None:
            continue
        out[caller.turn_id].append(
            {
                "run_id": run.id,
                "agent_id": run.agent_id,
                "agent_name": names[run.agent_id],
                "status": run.status,
                "reason": run.reason,
                "task": caller.thread_id is not None,
                **(usage.get(run.id) or {"usage": None, "cost_usd": None}),
            }
        )
    return out


@router.get("/{agent_id}/traces/{trace_id}", response_model=AgentTraceOut, dependencies=[READ])
async def get_agent_trace(
    request: Request,
    tenant: Tenant,
    user: User,
    store: Agents,
    traces: Traces,
    readers: Readers,
    agent_id: str,
    trace_id: str,
) -> dict[str, Any]:
    """실행 하나의 트레이스. 그 실행의 소유자나 `agent:approve` 만 본다. 이벤트를 읽기 전에
    소유자를 가린다. 이벤트가 없거나, approver 가 아닌 사람에게 소유자를 아직 정할 수 없으면(실행의
    `turn_start` 가 오기 전) 404 다. 트레이스 창은 그 404 를 보고 다시 읽는다. 다른 사람의 실행은
    403 이다. 본문은 그 대화를 읽는 사람만 받고, 허락으로 읽은 읽기는 감사에 남는다. 나머지
    approver 는 본문 없이 `bodies_hidden: true` 를 받는다."""
    doc = await get_agent_or_404(store, tenant, agent_id)
    owner = await traces.trace_owner(doc, trace_id)
    if not is_approver(user, doc):
        _check_owner(owner, user, f"trace {trace_id} not found")
    trace = await traces.trace(doc, trace_id)
    if trace is None:
        raise not_found(f"trace {trace_id} not found")
    standing = await _trace_standing(readers, doc, trace, owner, user)
    if not standing.reads:
        return without_bodies(trace)
    await read_by_grant(
        request, readers, doc, trace["session_id"], standing, user, name_session=True
    )
    return trace


async def _trace_standing(
    readers: SessionReaders,
    doc: Agent,
    trace: dict[str, Any],
    owner: str | None,
    user: Principal,
) -> SessionStanding:
    """트레이스의 본문을 읽는 자격이다. 미리 보기의 트레이스와 세션을 모르는 트레이스는 소유자만
    읽는다."""
    session_id = trace.get("session_id")
    if trace.get("preview_id") is None and isinstance(session_id, str):
        return await readers.standing(doc, session_id, owner, user)
    return SessionStanding(OWN if owner is not None and owner == user.sub else NO_ACCESS)


def _check_owner(owner: str | None, user: Principal, missing: str) -> None:
    """소유자를 아직 정할 수 없으면 404(missing), 다른 사람이면 403 이다."""
    if owner is None:
        raise not_found(missing)
    if owner != user.sub:
        raise not_session_owner()
