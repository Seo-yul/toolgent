"""Agent 세션의 내용을 누가 읽는가 (P90 5.1절·5.3절·5.4절).

세션의 내용은 소유자가 읽는다. 다른 사람은 허락(`store/agent_session_access.py`)이 열려 있는 동안만
읽는다. 허락은 두 가지다.

- **공유(`share`).** 소유자가 그 세션 하나를 Agent 를 만드는 사람들에게 연다. `SHARE_LIFETIME` 동안
  이고 다시 열면 그때부터 다시 센다. 열려 있는 동안 승인자(`is_approver`)가 읽는다.
- **열람(`inspect`).** `agent:inspect` 를 가진 사람이 사유를 적고 자기에게만 `INSPECT_LIFETIME` 동안
  연다. scope 는 읽을 때마다 다시 보므로 역할을 잃으면 남은 시간도 잃는다.

`SessionStanding.access` 가 부른 사람의 자격이다. `own` 은 소유자, `shared` 와 `inspect` 는 허락으로
읽는 사람, `none` 은 읽지 못하는 사람이다. 허락으로 읽는 사람에게는 그 허락의 끝(`until`)도 있다.
소유자는 라우트가 런타임의 세션 한 줄에서 읽어 넘긴다. **소유자를 모르면(None) 아무도 읽지
못한다.** 허락에 적힌 소유자가 그 소유자와 다르면 그 허락은 쓰지 않는다. 공유와 열람이 함께 열려
있으면 소유자가 연 공유로 읽는다. 런타임에 소유자를 묻지 않는 읽기(세션 파일)는 허락에 적힌
소유자로 정한다(`granted_standing`).

소유자에게는 열린 공유(끝과 읽은 사람)와 열람 기록(연 사람, 때, 사유)을 함께 준다. 세션이나
Agent 를 지우면 그 허락도 지운다. 외부 주소에서 지운 세션처럼 플랫폼을 거치지 않은 지우기는
런타임의 `session_deleted` 이벤트로 안다(`apply_runtime_events`).

**승인자** (P91 5.5절)는 그 테넌트의 `agent:approve` 를 가지고 그 Agent 를 고칠 수 있는(manage)
사람이다. 남의 대기 호출을 결정하거나 취소하고 공유된 대화를 읽는다. 편집 목록이 비면 manage 는
developer 이상이라 승인자는 지금처럼 `agent:approve` 를 가진 사람이다(D122). 열람은 `agent:inspect`
그대로다.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal

from toolgent.auth.object_access import Owned, can_act
from toolgent.auth.principal import Principal
from toolgent.services.telemetry.normalize import deleted_sessions
from toolgent.store.agent_session_access import (
    INSPECT,
    SHARE,
    MongoAgentSessionAccessStore,
    SessionGrant,
    ShareReader,
)
from toolgent.store.agents import Agent
from toolgent.store.base import new_id, to_millis, utcnow

APPROVE_SCOPE = "agent:approve"
INSPECT_SCOPE = "agent:inspect"
SHARE_LIFETIME = timedelta(days=7)
INSPECT_LIFETIME = timedelta(hours=1)

SessionAccess = Literal["own", "shared", "inspect", "none"]
OWN: SessionAccess = "own"
BY_SHARE: SessionAccess = "shared"
BY_INSPECTION: SessionAccess = "inspect"
NO_ACCESS: SessionAccess = "none"
GRANTED: frozenset[SessionAccess] = frozenset({BY_SHARE, BY_INSPECTION})


def is_approver(user: Principal, agent: Owned) -> bool:
    """user 가 agent 의 승인자인가 (P91 5.5절). 그 테넌트의 `agent:approve` 와 그 Agent 의 manage
    다."""
    return APPROVE_SCOPE in user.scopes_in(agent.tenant) and can_act(user, agent, "manage")


@dataclass(frozen=True)
class SessionStanding:
    """한 사람이 세션 하나에서 갖는 자격이다. `until` 은 허락으로 읽는 사람이 그 허락으로 읽을 수
    있는 끝이다. `share` 와 `inspections` 는 소유자에게만 있다."""

    access: SessionAccess
    until: datetime | None = None
    share: SessionGrant | None = None
    inspections: tuple[SessionGrant, ...] = ()

    @property
    def reads(self) -> bool:
        """내용을 읽는가. 소유자이거나 열린 허락으로 읽는다."""
        return self.access != NO_ACCESS

    @property
    def by_grant(self) -> bool:
        """소유자가 아니면서 허락으로 읽는가. 이 읽기는 감사에 남는다."""
        return self.access in GRANTED


class SessionReaders:
    def __init__(
        self, store: MongoAgentSessionAccessStore, *, now: Callable[[], datetime] = utcnow
    ):
        self.store = store
        self.now = now

    # -- 허락 열고 끝내기 ---------------------------------------------------------------

    async def share(self, agent: Agent, session_id: str, owner_sub: str) -> SessionGrant:
        """소유자의 공유를 열거나 끝을 지금부터 `SHARE_LIFETIME` 뒤로 늦춘다. 부른 사람이
        소유자인지는 라우트가 런타임에 물어 먼저 본다."""
        now = self.now()
        return await self.store.open_share(
            agent.tenant,
            agent.id,
            session_id,
            owner_sub=owner_sub,
            now=now,
            expires_at=now + SHARE_LIFETIME,
        )

    async def end_share(self, agent: Agent, session_id: str, owner_sub: str) -> bool:
        """그 사람의 공유를 끝낸다. 열린 공유를 끝냈으면 True 다. 런타임에 묻지 않으므로 Agent 가
        잠들어 있어도 끝낼 수 있다."""
        return await self.store.end_share(
            agent.tenant, agent.id, session_id, owner_sub=owner_sub, now=self.now()
        )

    async def inspect(
        self,
        agent: Agent,
        session_id: str,
        owner_sub: str,
        *,
        reader_sub: str,
        reader_name: str,
        reason: str,
    ) -> SessionGrant:
        """사유를 적고 그 사람에게만 `INSPECT_LIFETIME` 동안 연다. 기록은 세션을 지울 때까지
        남는다."""
        # 저장되는 값과 답이 같도록 Mongo 의 밀리초로 자른다
        now = to_millis(self.now())
        grant = SessionGrant(
            id=new_id(),
            tenant=agent.tenant,
            agent_id=agent.id,
            session_id=session_id,
            owner_sub=owner_sub,
            kind=INSPECT,
            reader_sub=reader_sub,
            reader_name=reader_name,
            reason=reason,
            opened_at=now,
            expires_at=now + INSPECT_LIFETIME,
        )
        await self.store.add_inspection(grant)
        return grant

    async def note_read(
        self, agent: Agent, session_id: str, *, reader_sub: str, reader_name: str
    ) -> None:
        """공유로 읽은 사람을 그 공유에 남긴다. 소유자가 누가 읽었는지 본다."""
        reader = ShareReader(sub=reader_sub, name=reader_name, at=self.now())
        await self.store.note_read(agent.tenant, agent.id, session_id, reader)

    # -- 자격 --------------------------------------------------------------------------

    async def standing(
        self, agent: Agent, session_id: str, owner_sub: str | None, user: Principal
    ) -> SessionStanding:
        """부른 사람이 그 세션에서 갖는 자격이다. owner_sub 는 런타임이 댄 소유자다."""
        now = self.now()
        grants = await self.store.for_sessions(agent.tenant, agent.id, [session_id])
        standing = _standing(grants, owner_sub, user, agent, now)
        if standing.access != OWN:
            return standing
        mine = [g for g in grants if g.owner_sub == owner_sub]
        share = next((g for g in mine if g.kind == SHARE and g.is_open(now)), None)
        return SessionStanding(
            OWN, share=share, inspections=tuple(g for g in mine if g.kind == INSPECT)
        )

    async def granted_standing(
        self, agent: Agent, session_id: str, user: Principal
    ) -> SessionStanding:
        """런타임에 소유자를 묻지 않는 읽기(세션 파일)의 자격이다. 열린 허락과 거기 적힌 소유자만
        보고, 허락으로 읽는 사람이 아니면 `none` 이다. 소유자 자신도 `none` 이다. 그 읽기는
        런타임이 소유자를 알아보기 때문이다."""
        grants = await self.store.for_sessions(agent.tenant, agent.id, [session_id])
        now = self.now()
        for owner_sub in dict.fromkeys(g.owner_sub for g in grants):
            standing = _standing(grants, owner_sub, user, agent, now)
            if standing.by_grant:
                return standing
        return SessionStanding(NO_ACCESS)

    async def access_of(
        self, agent: Agent, owners: Mapping[str, str | None], user: Principal
    ) -> dict[str, SessionStanding]:
        """세션 목록의 줄마다 부른 사람의 자격이다. owners 는 세션 id 와 그 줄이 댄 소유자다.
        소유자에게도 공유와 열람 기록은 싣지 않는다."""
        standings = await self.standings_of(agent, owners.items(), user)
        return {sid: standings[(sid, owner)] for sid, owner in owners.items()}

    async def standings_of(
        self, agent: Agent, pairs: Iterable[tuple[str, str | None]], user: Principal
    ) -> dict[tuple[str, str | None], SessionStanding]:
        """(세션, 소유자)마다 부른 사람의 자격이다. 한 세션에 소유자가 여럿 와도 따로 정한다. 남의
        것이 있을 때만 허락을 한 번 읽는다."""
        pairs = list(dict.fromkeys(pairs))
        others = {sid for sid, owner in pairs if owner != user.sub}
        grants = await self.store.for_sessions(agent.tenant, agent.id, others)
        by_session: dict[str, list[SessionGrant]] = {}
        for grant in grants:
            by_session.setdefault(grant.session_id, []).append(grant)
        now = self.now()
        return {
            (sid, owner): _standing(by_session.get(sid, ()), owner, user, agent, now)
            for sid, owner in pairs
        }

    # -- 지우기 ------------------------------------------------------------------------

    async def forget_session(self, agent: Agent, session_id: str) -> int:
        return await self.store.delete_session(agent.tenant, agent.id, session_id)

    async def forget_agent(self, agent: Agent) -> int:
        return await self.store.delete_agent(agent.tenant, agent.id)

    async def apply_runtime_events(self, docs: Iterable[dict[str, Any]]) -> None:
        """수집기 훅이다. 런타임이 지운 세션(`session_deleted`)의 허락을 지운다. 외부 주소에서 지운
        세션과, 런타임은 지웠는데 플랫폼이 허락을 지우지 못한 세션이 이 길로 정리된다. 겹쳐 읽은
        이벤트가 다시 와도 결과는 같다. 보존 기간이 지나 런타임이 치운 세션은 이벤트가 없어 그
        허락이 Agent 를 지울 때까지 남는다."""
        for tenant, agent_id, session_id in deleted_sessions(docs):
            await self.store.delete_session(tenant, agent_id, session_id)


def _standing(
    grants: Collection[SessionGrant],
    owner_sub: str | None,
    user: Principal,
    agent: Owned,
    now: datetime,
) -> SessionStanding:
    """소유자, 열린 허락, 부른 사람의 자격으로 정한다. 공유는 승인자가, 열람은 `agent:inspect` 가
    읽는다. 허락으로 읽으면 그 허락의 끝을 싣는다. 공유가 열람보다 먼저다."""
    if owner_sub is None:
        return SessionStanding(NO_ACCESS)
    if owner_sub == user.sub:
        return SessionStanding(OWN)
    live = [g for g in grants if g.owner_sub == owner_sub and g.is_open(now)]
    if is_approver(user, agent) and (share := next((g for g in live if g.kind == SHARE), None)):
        return SessionStanding(BY_SHARE, until=share.expires_at)
    mine = [g.expires_at for g in live if g.kind == INSPECT and g.reader_sub == user.sub]
    if INSPECT_SCOPE in user.scopes_in(agent.tenant) and mine:
        return SessionStanding(BY_INSPECTION, until=max(mine))
    return SessionStanding(NO_ACCESS)
