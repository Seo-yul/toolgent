"""Agent 런타임 프록시 라우트가 함께 쓰는 도우미 (D21, D65, D61).

세션은 그 세션을 연 호출자의 `sub` 가 소유하고 `agent:approve` scope 가 있으면 승인자다. 소유자는
런타임의 세션 한 줄(`user_sub`)에서 읽고(`owner_of`), 부른 사람의 읽기 자격은
`services/session_readers.py` 가 그 소유자로 정한다(P90 5.1절). 내용은 소유자와 허락으로 읽는
사람(`readable_session`)에게 가고, 허락으로 읽은 읽기는 감사에 남는다(`read_by_grant`). 승인자는
그 밖에 메타데이터만 받는다. 소유자가 아닌 결정자의 결정 응답은 줄인 스트림이다(`reduced_sse`,
P90 5.5절). 런타임 오류 본문 `{code, message, ...}` 는 플랫폼 형식 `{code, detail, ...}` 로 올린다.

런타임 능력에 기대는 라우트는 두 겹으로 가른다. 먼저 이 에이전트의 기록
(`status.runtime.features`, 스냅숏 이미지의 init 이 알린 이름)에 그 이름이 없으면 런타임을
부르지 않고 409 runtime_feature_missing 이다. 기록은 새 파드의 init 이 쓰므로 롤링 중에는 기록에
이름이 있어도 옛 파드가 요청을 받을 수 있다. 그 파드는 새 라우트를 모르므로 FastAPI 기본
404·405 로 답하고, 본문에 `code` 가 없고 `detail` 이 글자인 그 모양만 409 runtime_rolling 으로
바꾼다. `session_not_found` 같은 런타임의 404 는 그대로 넘긴다.

옛 파드가 거절하지 않고 조용히 버리는 요청은 따로 가른다. 세션 목록의 제목 검색은 런타임이
되돌려준 `q` 가 없으면 옛 파드가 답한 것이다(`runtime_rolling`). 첨부 턴은 phase 까지 보는
`require_rolled_out` 으로 가른다(`turn_attachments`). 문서에 기억된 phase 가 Ready 가 아니면 상태를
한 번 새로 읽어 그 값으로 다시 가른다. 파드가 모두 지금 템플릿이고 하나가 준비됐으면 phase 가
Rolling 이어도 보낸다. 깨운 Agent 가 레플리카를 모두 띄우기 전이 그렇다(P44 8절).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

from fastapi import HTTPException, Request
from starlette.responses import Response

from toolgent.api._common import audit_read, error, or_404
from toolgent.api._download import download_response
from toolgent.api._sse import ClosingStreamingResponse
from toolgent.api.auth import display_name
from toolgent.auth.principal import Principal
from toolgent.errors import ForwardedError, detail_of
from toolgent.services.agent_features import ATTACHMENTS, RUNTIME_FEATURE_MISSING, RUNTIME_ROLLING
from toolgent.services.agent_runtime import (
    ProxyResponse,
    read_json,
    sse_block,
    sse_blocks,
    sse_message,
)
from toolgent.services.agent_status import READY_PHASE
from toolgent.services.agents import AgentService
from toolgent.services.approval_choices import ApprovalChoiceService
from toolgent.services.chat_uploads import ChatUploadService
from toolgent.services.runs.service import RunService
from toolgent.services.session_readers import (
    APPROVE_SCOPE,
    BY_SHARE,
    SessionReaders,
    SessionStanding,
)
from toolgent.services.turn_person import TurnDelegation
from toolgent.store.agents import Agent, MongoAgentStore

# FastAPI 가 모르는 경로와 메서드에 내는 상태다. 본문은 `{"detail": "Not Found"}` 꼴이다
ROUTE_MISSING_STATUSES: frozenset[int] = frozenset({404, 405})
NOT_SESSION_OWNER = "not_session_owner"
# 세션 한 줄의 칸 가운데 내용인 것이다(P90 5.1절). 첫 메시지의 첫 줄이거나 소유자가 지은 이름이다
ROW_CONTENT: frozenset[str] = frozenset({"title"})
# 읽지 못하는 승인자가 받는 세션 상세의 칸이다(P90 5.2절). 나머지 칸(메시지 요약, 전사, 앞으로
# 생길 칸)은 내용일 수 있어 버린다
DETAIL_METADATA: tuple[str, ...] = ("pending", "poll_seconds")
# 소유자가 아닌 결정자가 받는 결정 스트림의 이벤트와 그 칸이다(P90 5.5절). None 은 통째로다.
# 여기 없는 이벤트와 칸은 버린다. 그래서 새 이벤트 이름은 정해 두기 전까지 나가지 않는다
REDUCED_EVENTS: dict[str, frozenset[str] | None] = {
    "interrupt": None,
    "done": frozenset({"session_id", "turn", "turn_id", "trace_id", "usage", "tool_calls"}),
    "error": frozenset({"session_id", "turn_id", "trace_id", "code"}),
}
# 런타임 오류를 줄일 때 남기는 칸이다. 스트림이 시작되기 전의 거절이다
REDUCED_ERROR_KEYS: tuple[str, ...] = ("code", "detail")


def get_turns(request: Request) -> TurnDelegation:
    """세 턴 라우트(채팅, 결정, 다시 생성)가 런타임을 부르는 앞뒤의 일이다(P53). 위임을 열고
    소유자 기록을 적고 위임을 스스로 끝낸다."""
    state = request.app.state
    return TurnDelegation(state.turn_grants, state.agent_session_owners)


def get_approval_choices(request: Request) -> ApprovalChoiceService:
    """기억한 승인 선택이다(P43 5절). 세 턴 라우트가 싣고 결정이 기억하며 계정 화면이 보고
    지운다."""
    return request.app.state.approval_choices


def get_session_readers(request: Request) -> SessionReaders:
    """세션의 내용을 읽을 사람을 정하는 서비스다 (P90 5.1절). 공유와 열람을 열고 부른 사람의 자격을
    답한다."""
    return request.app.state.session_readers


def get_run_service(request: Request) -> RunService:
    return request.app.state.run_service


def get_enabled_runs(request: Request) -> RunService | None:
    """백그라운드 실행을 켰을 때의 실행 서비스(P41). 끄면 None 이라 세션 라우트가 실행 기록을 보지
    않는다."""
    return get_run_service(request) if request.app.state.settings.runs_enabled else None


async def get_agent_or_404(store: MongoAgentStore, tenant: str, agent_id: str) -> Agent:
    return or_404(await store.get(agent_id, tenant=tenant), "agent", agent_id)


def is_approver(user: Principal, tenant: str) -> bool:
    return APPROVE_SCOPE in user.scopes_in(tenant)


def session_row_of(body: Any) -> dict[str, Any] | None:
    """런타임 응답에 든 세션 한 줄이다. 세션 상세는 `session` 아래에 그 줄이 있고, 보류 요청은
    본문 자체가 그 줄의 칸(`user_sub`)을 가진다. 본문이 객체가 아니면 None 이다."""
    if not isinstance(body, dict):
        return None
    return body["session"] if isinstance(body.get("session"), dict) else body


def _row_owner(body: Any) -> Any:
    """세션 한 줄의 `user_sub` 를 있는 그대로 준다. `check_owner` 는 글자가 아닌 값도 남의 것으로
    본다."""
    row = session_row_of(body)
    return row.get("user_sub") if row is not None else None


def owner_of(body: Any) -> str | None:
    """런타임 응답이 대는 세션 소유자다. 비지 않은 글자로 대지 않으면 None 이다."""
    owner = _row_owner(body)
    return owner if isinstance(owner, str) and owner else None


def not_session_owner(detail: str = "session belongs to another user") -> HTTPException:
    return error(403, NOT_SESSION_OWNER, detail)


def check_owner(body: Any, user_sub: str, approver: bool) -> None:
    """런타임 응답의 세션 소유자이거나 approver 만 본다. 소유자를 대지 않으면 approver 만
    본다(P90 5.1절)."""
    if not approver and _row_owner(body) != user_sub:
        raise not_session_owner()


async def session_owner_sub(
    service: AgentService, doc: Agent, session_id: str, user: Principal
) -> str | None:
    """그 세션의 소유자를 런타임에 묻는다. 허락을 열기 전에 부른다(P90 5.3절·5.4절). 허락에 적는
    소유자는 요청이 아니라 런타임의 세션 한 줄에서 온다. 가벼운 읽기이고 승인자 헤더를 싣지
    않는다. 없는 세션과 잠든 Agent 는 런타임 프록시의 오류 그대로다."""
    st, body = await service.proxy.session(
        doc, session_id, user_sub=user.sub, approver=False, view="progress"
    )
    expect_status(st, body)
    return owner_of(body)


async def runtime_session(
    service: AgentService,
    doc: Agent,
    session_id: str,
    user: Principal,
    *,
    approver: bool,
    view: str | None = None,
) -> Any:
    """런타임 세션 상세다. 런타임의 오류는 그대로 올린다. 플랫폼의 길에서는 런타임이 소유자를 보지
    않으므로 누가 읽는지는 부르는 쪽이 정한다(`owned_session`, `readable_session`). view 는 진행 중
    턴을 따라가는 가벼운 읽기(`progress`, P78 2절)다."""
    st, body = await service.proxy.session(
        doc, session_id, user_sub=user.sub, approver=approver, view=view
    )
    expect_status(st, body)
    return body


async def owned_session(
    service: AgentService,
    doc: Agent,
    session_id: str,
    user: Principal,
    *,
    approver: bool,
    view: str | None = None,
) -> Any:
    """런타임 세션 상세다. 소유자이거나 approver 일 때만 돌려준다. 내용을 가리지 않으므로 소유자만
    부르는 라우트(평가, 미리 보기 세션)가 쓴다."""
    body = await runtime_session(service, doc, session_id, user, approver=approver, view=view)
    check_owner(body, user.sub, approver)
    return body


async def readable_session(
    service: AgentService,
    readers: SessionReaders,
    doc: Agent,
    session_id: str,
    user: Principal,
    *,
    view: str | None = None,
) -> tuple[Any, SessionStanding]:
    """런타임 세션 상세와 부른 사람의 자격이다(P90 5.1절). 소유자, 허락으로 읽는 사람, approver 만
    받고 나머지는 403 not_session_owner 다. 자격이 `none` 인 approver 에게 내용을 주지 않는 것은
    부르는 쪽의 일이다(`session_metadata`)."""
    approver = is_approver(user, doc.tenant)
    body = await runtime_session(service, doc, session_id, user, approver=approver, view=view)
    standing = await readers.standing(doc, session_id, owner_of(body), user)
    if not (standing.reads or approver):
        raise not_session_owner()
    return body, standing


def session_metadata(body: Any) -> dict[str, Any]:
    """읽지 못하는 approver 가 받는 세션 상세다(P90 5.2절). 세션 한 줄에서 내용(`ROW_CONTENT`)을
    빼고, 그 밖의 칸은 `DETAIL_METADATA` 만 둔다. 세션 한 줄이 객체가 아니면 빈 줄이다."""
    if not isinstance(body, dict):
        return {"session": {}}
    row = body["session"] if isinstance(body.get("session"), dict) else {}
    out = {k: body[k] for k in DETAIL_METADATA if k in body}
    return {"session": {k: v for k, v in row.items() if k not in ROW_CONTENT}, **out}


async def read_by_grant(
    request: Request,
    readers: SessionReaders,
    doc: Agent,
    session_id: str,
    standing: SessionStanding,
    user: Principal,
    *,
    name_session: bool = False,
) -> None:
    """허락으로 읽은 읽기를 감사에 남기고, 공유로 읽었으면 그 공유에 읽은 사람을 남긴다(P90 5.3절·
    5.7절). 소유자의 읽기에는 아무것도 하지 않는다. 경로에 세션이 없는 읽기(트레이스)는
    name_session 으로 감사 행의 resource_id 를 그 세션으로 둔다."""
    if not standing.by_grant:
        return
    audit_read(request, resource_id=session_id if name_session else None)
    if standing.access == BY_SHARE:
        await readers.note_read(
            doc, session_id, reader_sub=user.sub, reader_name=display_name(user) or ""
        )


def require_runtime_feature(doc: Agent, name: str) -> None:
    """런타임 능력에 기대는 프록시 라우트의 가르기다(D65). 이 에이전트의 스냅숏 이미지가 알린 기록에
    그 이름이 없으면 기록이 아예 없을 때도 런타임을 부르지 않고 409 다. 옛 이미지의 404·405 에
    판정을 맡기지 않는다."""
    if not doc.image_reports(name):
        raise error(
            409,
            RUNTIME_FEATURE_MISSING,
            f"the deployed runtime image has not reported the {name!r} capability",
            feature=name,
        )


async def require_rolled_out(service: AgentService, doc: Agent, name: str) -> None:
    """옛 파드가 조용히 버리는 요청의 가르기다. 기록에 이름이 있고 phase 가 Ready 여야
    보낸다. 첨부 턴(P36 F11b)이 부른다.

    기억된 phase 는 상태 조회가 값을 바꿀 때만 적히므로, Ready 가 아니면 거절하기 전에 상태를
    한 번 새로 읽어 그 phase 로 다시 가른다. 재배포 뒤 아무도 상태를 보지 않았다고 계속 막히지
    않게 하려는 것이다. 그래도 Ready 가 아니면, 모든 파드가 지금 템플릿이고 하나가 준비됐을 때만
    보내고 아니면 409 runtime_rolling 이다. 옛 템플릿의 파드는 첨부를 조용히 버리지만, 지금
    템플릿의 파드만 남았으면 원하는 수가 모두 준비되기 전이라도 받는다. 깨운 Agent 가 레플리카를
    모두 띄우기 전이 그렇다(P44 8절). 잠든 Agent 는 부르는 라우트의 게이트가 먼저 깨운다."""
    require_runtime_feature(doc, name)
    phase = doc.last_phase
    if phase != READY_PHASE:
        observed = await service.status(doc)
        phase = observed["phase"] if observed is not None else None
    if phase != READY_PHASE and not await service.sleep.ready_now(doc):
        raise error(
            409,
            RUNTIME_ROLLING,
            f"the agent is {phase or 'not observed'}, not {READY_PHASE}; "
            "the rollout may still be in progress",
            feature=name,
        )


async def turn_attachments(
    service: AgentService,
    uploads: ChatUploadService,
    doc: Agent,
    user_sub: str,
    ids: list[str],
) -> list[dict[str, Any]] | None:
    """턴에 싣는 첨부의 런타임 모양이다(P36 9절). 없으면 None 이다. 업로드마다 테넌트·Agent·sub 와
    만료를 먼저 보고(422 unknown_upload), 그다음 첨부를 아는 새 파드만 받는지 가른다. 업로드는
    이 자리에서 지우지 않는다. 입구에서 거절되면 다시 보낼 수 있어야 하기 때문이다."""
    if not ids:
        return None
    attachments = await uploads.resolve(doc, user_sub, ids)
    await require_rolled_out(service, doc, ATTACHMENTS)
    return attachments


def runtime_rolling(feature: str) -> HTTPException:
    """기록에는 그 능력이 있는데 그것을 모르는 옛 파드가 답했다. 롤링이 아직 끝나지 않았다."""
    return error(
        409,
        RUNTIME_ROLLING,
        f"a runtime pod without the {feature!r} capability answered; "
        "the rollout is still in progress",
        feature=feature,
    )


def is_route_missing(status_code: int, body: Any) -> bool:
    """FastAPI 기본 404·405 인가. 런타임의 오류는 맨 위에 `code` 가 있어 이 모양이 아니다."""
    return (
        status_code in ROUTE_MISSING_STATUSES
        and isinstance(body, dict)
        and "code" not in body
        and isinstance(body.get("detail"), str)
    )


def runtime_error(
    status_code: int,
    body: Any,
    *,
    headers: dict[str, str] | None = None,
    feature: str | None = None,
) -> HTTPException:
    """런타임 오류 본문 `{code, message, ...extra}` 를 플랫폼 형식 `{code, detail, ...extra}` 로
    올린다. 플랫폼 API 는 스트리밍 경로까지 이 한 형식이라 UI 가 오류 코드를 한 곳에서 읽는다.

    feature 는 런타임 능력에 기대는 라우트가 그 이름을 준다. 그 라우트를 모르는 옛 파드의
    FastAPI 기본 404·405 는 409 runtime_rolling 이다. 넘긴 답은 `ForwardedError` 라 플랫폼의 오류
    코드표 검사가 건너뛰고, 플랫폼 자신의 runtime_rolling 은 평범한 HTTPException 이라 검사를
    받는다 (P74 2.2절)."""
    if feature is not None and is_route_missing(status_code, body):
        return runtime_rolling(feature)
    extra: dict[str, Any] = {}
    if isinstance(body, dict):
        code = str(body.get("code") or "runtime_error")
        detail = str(body.get("message") or body.get("detail") or body)
        extra = {k: v for k, v in body.items() if k not in ("code", "message", "detail")}
    else:
        code, detail = "runtime_error", f"runtime answered HTTP {status_code}"
    return ForwardedError(status_code, {"code": code, "detail": detail, **extra}, headers=headers)


def expect_status(
    status_code: int, body: Any, *, ok: int = 200, feature: str | None = None
) -> None:
    """런타임 JSON 응답의 상태가 ok 가 아니면 `runtime_error` 로 올린다."""
    if status_code != ok:
        raise runtime_error(status_code, body, feature=feature)


async def stream_error(proxied: ProxyResponse, *, feature: str | None = None) -> HTTPException:
    """스트림 응답의 오류다. 오류는 스트림이 시작되기 전에 오므로 본문을 끝까지 읽어(읽기가 끝나면
    런타임 연결이 닫힌다) 플랫폼 형식으로 바꾼다. Retry-After 는 헤더와 `detail.retry_after` 양쪽에
    남는다."""
    body = await read_json(proxied)
    retry_after = proxied.headers.get("retry-after")
    if retry_after and isinstance(body, dict):
        body = {"retry_after": retry_after, **body}
    keep = {"retry-after": retry_after} if retry_after else None
    return runtime_error(proxied.status, body, headers=keep, feature=feature)


async def proxied_sse(
    proxied: ProxyResponse, *, feature: str | None = None
) -> ClosingStreamingResponse:
    """성공 응답은 그대로 넘기고 오류는 `stream_error` 로 올린다. 브라우저가 끊으면
    `ClosingStreamingResponse` 가 본문을 바로 닫아 런타임 연결과 터널이 함께 닫힌다."""
    if proxied.status >= 400:
        raise await stream_error(proxied, feature=feature)
    return _sse_response(proxied, proxied.body)


async def reduced_sse(proxied: ProxyResponse) -> ClosingStreamingResponse:
    """소유자가 아닌 결정자가 받는 결정 응답이다(P90 5.5절). 스트림은 `REDUCED_EVENTS` 의 이벤트와
    칸만 남기고, keepalive 주석은 그대로 넘겨 긴 턴이 끊기지 않게 한다. 헤더는 그대로다. 스트림이
    시작되기 전의 거절은 `code` 와 `detail` 만 남긴다."""
    if proxied.status >= 400:
        raise reduced_refusal(await stream_error(proxied))
    return _sse_response(proxied, _reduced_body(proxied))


def reduced_refusal(refusal: HTTPException) -> HTTPException:
    """런타임 거절을 `REDUCED_ERROR_KEYS` 만 남긴 것으로 바꾼다. 헤더(Retry-After)는 그대로다."""
    detail = detail_of(refusal)
    kept = {k: detail[k] for k in REDUCED_ERROR_KEYS if k in detail}
    return ForwardedError(refusal.status_code, kept, headers=refusal.headers)


def reduced_event(event: str, data: dict[str, Any]) -> tuple[str, dict[str, Any]] | None:
    """줄인 스트림이 넘기는 이벤트 하나다. 넘기지 않는 이벤트는 None 이다."""
    if event not in REDUCED_EVENTS:
        return None
    keys = REDUCED_EVENTS[event]
    return event, data if keys is None else {k: v for k, v in data.items() if k in keys}


async def _reduced_body(proxied: ProxyResponse) -> AsyncIterator[str]:
    """런타임 SSE 를 블록마다 줄인다. 응답이 끝나거나 클라이언트가 떠나면 런타임 본문을 닫는다."""
    try:
        async for block in sse_blocks(proxied):
            if _is_comment(block):
                yield f"{block}\n\n"
            elif (parsed := sse_block(block)) and (kept := reduced_event(*parsed)) is not None:
                yield sse_message(*kept)
    finally:
        await proxied.body.aclose()


def _is_comment(block: str) -> bool:
    """SSE 주석 블록(`: keepalive`)인가. 줄이 모두 `:` 로 시작한다."""
    lines = [line for line in block.splitlines() if line]
    return bool(lines) and all(line.startswith(":") for line in lines)


def _sse_response(proxied: ProxyResponse, body: AsyncIterator[Any]) -> ClosingStreamingResponse:
    headers = dict(proxied.headers)
    media_type = headers.pop("content-type", None)
    return ClosingStreamingResponse(
        body, status_code=proxied.status, media_type=media_type, headers=headers
    )


async def proxied_download(proxied: ProxyResponse, path: str, *, feature: str) -> Response:
    """런타임의 바이트 스트림을 내려받기로 낸다. 런타임의 헤더는 버리고 `_download` 가 다시
    만든다. 세션 파일 내려받기(P36 F12)가 부른다."""
    if proxied.status >= 400:
        raise await stream_error(proxied, feature=feature)
    return download_response(proxied.body, path)
