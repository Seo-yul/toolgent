"""Agent 세션의 내용을 소유자가 아닌 사람이 읽게 하는 허락 (P90 5.8절).

agent_session_access {_id, tenant, agent_id, session_id, owner_sub, kind, reader_sub?,
reader_name?, reason?, read_by?, opened_at, expires_at, purge_at?}

허락은 두 가지다. `share` 는 소유자가 Agent 를 만드는 사람들에게 연 공유이고 세션마다 한 줄이다.
`_id` 가 (Agent, 세션)에서 나오므로 다시 열면 그 줄의 끝(`expires_at`)만 늦춘다. 읽은 사람은 처음
읽은 때와 함께 `read_by` 에 한 번 남는다. `inspect` 는 사유를 적고 연 열람이고 열 때마다 한 줄이다.
연 사람(`reader_sub`, `reader_name`)과 사유(`reason`)를 담는다.

`owner_sub` 는 허락을 만들 때 런타임의 세션 한 줄이 댄 소유자다. 허락이 열려 있는가는 읽는 쪽
(`services/session_readers.py`)이 `expires_at` 을 지금과 견줘 정한다. 끝난 공유는 `purge_at` 의 TTL
인덱스가 지운다. 열람 줄에는 `purge_at` 이 없어 세션이나 Agent 를 지울 때까지 남는다. 소유자가
누가 왜 열었는지를 계속 볼 수 있어야 하기 때문이다.
"""

from __future__ import annotations

from collections.abc import Collection
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from pymongo import ASCENDING, ReturnDocument
from pymongo.asynchronous.database import AsyncDatabase

from toolgent.store.agent_session_owners import owner_key
from toolgent.store.base import UtcDatetime, ensure_ttl_index

AGENT_SESSION_ACCESS = "agent_session_access"

GrantKind = Literal["share", "inspect"]
SHARE: GrantKind = "share"
INSPECT: GrantKind = "inspect"


def share_key(agent_id: str, session_id: str) -> str:
    """공유 줄의 `_id` 다. 세션마다 하나다. 열람 줄의 `_id` 는 UUID 라 이 꼴과 겹치지 않는다."""
    return f"share:{owner_key(agent_id, session_id)}"


class ShareReader(BaseModel):
    """공유된 세션을 읽은 사람과 처음 읽은 때다."""

    sub: str
    name: str = ""
    at: UtcDatetime


class SessionGrant(BaseModel):
    """허락 한 줄이다. `read_by` 는 공유에만, `reader_sub`·`reader_name`·`reason` 은 열람에만
    있다."""

    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    id: str = Field(alias="_id")
    tenant: str
    agent_id: str
    session_id: str
    owner_sub: str
    kind: GrantKind
    reader_sub: str | None = None
    reader_name: str | None = None
    reason: str | None = None
    read_by: list[ShareReader] = Field(default_factory=list)
    opened_at: UtcDatetime
    expires_at: UtcDatetime

    def is_open(self, now: datetime) -> bool:
        """그때 아직 열려 있는가. TTL 이 지우기 전의 끝난 공유와 끝난 열람을 가른다."""
        return self.expires_at > now


def _agent_query(tenant: str, agent_id: str, **more: Any) -> dict[str, Any]:
    return {"tenant": tenant, "agent_id": agent_id, **more}


class MongoAgentSessionAccessStore:
    def __init__(self, db: AsyncDatabase):
        self.coll = db[AGENT_SESSION_ACCESS]

    async def init_schema(self) -> None:
        await self.coll.create_index(
            [("agent_id", ASCENDING), ("session_id", ASCENDING)], name="ix_agent_session"
        )
        await ensure_ttl_index(self.coll, "purge_at", 0, "ttl_purge_at")

    async def open_share(
        self,
        tenant: str,
        agent_id: str,
        session_id: str,
        *,
        owner_sub: str,
        now: datetime,
        expires_at: datetime,
    ) -> SessionGrant:
        """공유를 열거나 열린 공유의 끝을 늦춘다. 늦출 때는 연 시각과 읽은 사람이 그대로다. 끝난
        줄이 아직 남아 있거나(TTL 은 1분마다 돈다) 줄의 소유자가 다르면 먼저 지우므로, 그때의 공유는
        새 줄로 시작한다(연 때는 지금이고 읽은 사람은 비어 있다)."""
        key = share_key(agent_id, session_id)
        stale = [{"expires_at": {"$lte": now}}, {"owner_sub": {"$ne": owner_sub}}]
        await self.coll.delete_one({"_id": key, "$or": stale})
        doc = await self.coll.find_one_and_update(
            {"_id": key},
            {
                "$set": {"owner_sub": owner_sub, "expires_at": expires_at, "purge_at": expires_at},
                "$setOnInsert": {
                    "tenant": tenant,
                    "agent_id": agent_id,
                    "session_id": session_id,
                    "kind": SHARE,
                    "read_by": [],
                    "opened_at": now,
                },
            },
            upsert=True,
            return_document=ReturnDocument.AFTER,
        )
        return SessionGrant.model_validate(doc)

    async def end_share(
        self, tenant: str, agent_id: str, session_id: str, *, owner_sub: str, now: datetime
    ) -> bool:
        """그 소유자의 공유를 지운다. 지운 공유가 그때 열려 있었으면 True 다. 이미 끝난 줄은 TTL
        보다 먼저 지우지만 끝낸 것으로 치지 않는다. 남의 공유는 건드리지 않는다."""
        doc = await self.coll.find_one_and_delete(
            _agent_query(tenant, agent_id, _id=share_key(agent_id, session_id), owner_sub=owner_sub)
        )
        return doc is not None and SessionGrant.model_validate(doc).is_open(now)

    async def add_inspection(self, grant: SessionGrant) -> None:
        """열람 한 줄을 적는다. `read_by` 와 `purge_at` 은 공유의 칸이라 싣지 않는다."""
        await self.coll.insert_one(grant.model_dump(by_alias=True, exclude={"read_by"}))

    async def note_read(
        self, tenant: str, agent_id: str, session_id: str, reader: ShareReader
    ) -> None:
        """열린 공유에 읽은 사람을 남긴다. 그 사람이 이미 있으면 처음 읽은 때를 그대로 둔다."""
        await self.coll.update_one(
            {
                "_id": share_key(agent_id, session_id),
                "tenant": tenant,
                "agent_id": agent_id,
                "expires_at": {"$gt": reader.at},
                "read_by.sub": {"$ne": reader.sub},
            },
            {"$push": {"read_by": reader.model_dump()}},
        )

    async def for_sessions(
        self, tenant: str, agent_id: str, session_ids: Collection[str]
    ) -> list[SessionGrant]:
        """그 세션들의 허락을 연 차례로 준다. 끝난 것도 들어 있으므로 읽는 쪽이 `is_open` 으로
        가른다."""
        if not session_ids:
            return []
        query = _agent_query(tenant, agent_id, session_id={"$in": list(session_ids)})
        cursor = self.coll.find(query).sort("opened_at", ASCENDING)
        return [SessionGrant.model_validate(doc) async for doc in cursor]

    async def delete_session(self, tenant: str, agent_id: str, session_id: str) -> int:
        res = await self.coll.delete_many(_agent_query(tenant, agent_id, session_id=session_id))
        return res.deleted_count

    async def delete_agent(self, tenant: str, agent_id: str) -> int:
        res = await self.coll.delete_many(_agent_query(tenant, agent_id))
        return res.deleted_count
