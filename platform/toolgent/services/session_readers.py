"""Agent 세션의 내용을 누가 읽는가 (P90 5.1절·5.3절·5.4절).

세션의 내용은 소유자가 읽는다. 다른 사람은 허락(`store/agent_session_access.py`)이 열려 있는 동안만
읽는다. 허락은 두 가지다.

- **공유(`share`).** 소유자가 그 세션 하나를 Agent 를 만드는 사람들에게 연다. `SHARE_LIFETIME` 동안
  이고 다시 열면 그때부터 다시 센다. 열려 있는 동안 그 테넌트의 `agent:approve` 가 읽는다.
- **열람(`inspect`).** `agent:inspect` 를 가진 사람이 사유를 적고 자기에게만 `INSPECT_LIFETIME` 동안
  연다. scope 는 읽을 때마다 다시 보므로 역할을 잃으면 남은 시간도 잃는다.

`SessionStanding.access` 가 부른 사람의 자격이다. `own` 은 소유자, `shared` 와 `inspect` 는 허락으로
읽는 사람, `none` 은 읽지 못하는 사람이다. 소유자는 라우트가 런타임의 세션 한 줄에서 읽어 넘긴다.
**소유자를 모르면(None) 아무도 읽지 못한다.** 허락에 적힌 소유자가 그 소유자와 다르면 그 허락은
쓰지 않는다. 공유와 열람이 함께 열려 있으면 소유자가 연 공유로 읽는다.

소유자에게는 열린 공유(끝과 읽은 사람)와 열람 기록(연 사람, 때, 사유)을 함께 준다. 세션이나
Agent 를 지우면 그 허락도 지운다.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from toolgent.auth.principal import Principal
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


@dataclass(frozen=True)
class SessionStanding:
    """한 사람이 세션 하나에서 갖는 자격이다. `share` 와 `inspections` 는 소유자에게만 있다."""

    access: SessionAccess
    share: SessionGrant | None = None
    inspections: tuple[SessionGrant, ...] = ()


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
        """그 사람의 공유를 끝낸다. 끝낸 공유가 있었으면 True 다. 런타임에 묻지 않으므로 Agent 가
        잠들어 있어도 끝낼 수 있다."""
        return await self.store.end_share(agent.tenant, agent.id, session_id, owner_sub=owner_sub)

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
        access = _access(grants, owner_sub, user, agent.tenant, now)
        if access != OWN:
            return SessionStanding(access)
        mine = [g for g in grants if g.owner_sub == owner_sub]
        share = next((g for g in mine if g.kind == SHARE and g.is_open(now)), None)
        return SessionStanding(OWN, share, tuple(g for g in mine if g.kind == INSPECT))

    async def access_of(
        self, agent: Agent, owners: Mapping[str, str | None], user: Principal
    ) -> dict[str, SessionAccess]:
        """세션 목록의 줄마다 부른 사람의 자격이다. owners 는 세션 id 와 그 줄이 댄 소유자다. 남의
        줄이 있을 때만 허락을 한 번 읽는다."""
        others = [sid for sid, owner in owners.items() if owner != user.sub]
        grants = await self.store.for_sessions(agent.tenant, agent.id, others)
        by_session: dict[str, list[SessionGrant]] = {}
        for grant in grants:
            by_session.setdefault(grant.session_id, []).append(grant)
        now = self.now()
        return {
            sid: _access(by_session.get(sid, ()), owner, user, agent.tenant, now)
            for sid, owner in owners.items()
        }

    # -- 지우기 ------------------------------------------------------------------------

    async def forget_session(self, agent: Agent, session_id: str) -> int:
        return await self.store.delete_session(agent.tenant, agent.id, session_id)

    async def forget_agent(self, agent: Agent) -> int:
        return await self.store.delete_agent(agent.tenant, agent.id)


def _access(
    grants: Collection[SessionGrant],
    owner_sub: str | None,
    user: Principal,
    tenant: str,
    now: datetime,
) -> SessionAccess:
    """소유자, 열린 허락, 부른 사람의 scope 로 자격을 정한다."""
    if owner_sub is None:
        return NO_ACCESS
    if owner_sub == user.sub:
        return OWN
    scopes = user.scopes_in(tenant)
    live = [g for g in grants if g.owner_sub == owner_sub and g.is_open(now)]
    if APPROVE_SCOPE in scopes and any(g.kind == SHARE for g in live):
        return BY_SHARE
    if INSPECT_SCOPE in scopes and any(
        g.kind == INSPECT and g.reader_sub == user.sub for g in live
    ):
        return BY_INSPECTION
    return NO_ACCESS
