"""객체의 소유자를 적는 곳 (P91 5.1절, 5.7절).

만들 때는 만든 주체가 소유자다(`object_access.person_owner`). 서비스(`svc:`)와 서비스
어카운트(`sa:`)는 사람이 아니라 소유자가 없다. 복제본은 복제한 사람이 소유자이고 접근 기록은 비어
있다. Agent 의 미리 보기는 소유자가 없다. 원본으로 판정하기 때문이다.

허브 항목은 새 칸 없이 `created_by` 가 소유자다. 앞 판은 모르는 최상위 칸을 든 항목을 렌더하지
않기 때문이다(`HubItem.from_doc` `newer_fields`). 게시한 항목(internal, published, agent)은 원본의
소유자를 적는다. 어느 항목이 원본을 따르는지와 항목에 적힌 소유자는 `store/hub.py` 가 정한다
(`OWNER_SOURCE_FIELDS`, `HubItem.recorded_owner`).

`fill_owners` 는 시작할 때마다 돈다. 소유자 칸이 없는 문서에만 그 칸 하나를 조건부로 쓰고
`seq` 는 올리지 않는다. 앞 판의 레플리카가 롤링 업데이트 도중이나 롤백 뒤에 만든 문서도 다음
시작에서 채운다. 두 번째 실행은 아무것도 바꾸지 않는다. `Services.start` 가 서빙하기 전에
`OwnerFill` 로 부른다.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from typing import Any

from pymongo import ASCENDING, UpdateOne
from pymongo.asynchronous.collection import AsyncCollection
from pymongo.asynchronous.database import AsyncDatabase

from toolgent.auth.object_access import person_owner
from toolgent.store.agents import AGENTS, NOT_PREVIEW
from toolgent.store.backend_apis import APIS
from toolgent.store.data_services import DATA_SERVICES
from toolgent.store.gateways import GATEWAYS
from toolgent.store.hub import (
    AGENT_KIND,
    HUB_ITEMS,
    HUB_KINDS,
    OWNER_SOURCE_FIELDS,
    PUBLISHED_KIND,
    HubItem,
)
from toolgent.store.knowledge import KNOWLEDGE_BASES
from toolgent.store.mcp_servers import MCP_SERVERS
from toolgent.store.skills import SKILL_REVISIONS, SKILLS

logger = logging.getLogger("toolgent.owners")

OWNER_FIELD = "owner"
# 여섯 종류의 컬렉션과, 소유자를 채우지 않는 문서의 조건. Agent 는 미리 보기를 뺀다
_RECORD_COLLECTIONS: tuple[tuple[str, dict[str, Any]], ...] = (
    (AGENTS, NOT_PREVIEW),
    (GATEWAYS, {}),
    (MCP_SERVERS, {}),
    (APIS, {}),
    (DATA_SERVICES, {}),
    (KNOWLEDGE_BASES, {}),
)
# 게시한 항목의 종류 → 원본의 컬렉션. 원본 id 의 칸은 `OWNER_SOURCE_FIELDS` 다
_SOURCE_COLLECTIONS: dict[str, str] = {
    "internal": MCP_SERVERS,
    PUBLISHED_KIND: GATEWAYS,
    AGENT_KIND: AGENTS,
}


def _absent(field: str) -> dict[str, Any]:
    return {field: {"$exists": False}}


async def _write(
    coll: AsyncCollection, field: str, values: dict[Any, str | None], missing: dict[str, Any]
) -> int:
    """values(문서 id → 값)를 아직 missing 에 맞는 문서에만 쓴다. 쓴 수다."""
    if not values:
        return 0
    writes = [
        UpdateOne({"_id": doc_id, **missing}, {"$set": {field: value}})
        for doc_id, value in values.items()
    ]
    res = await coll.bulk_write(writes, ordered=False)
    return res.modified_count


async def _fill_records(db: AsyncDatabase) -> int:
    """여섯 종류는 `updated_by` 에서 채운다. 마지막으로 고친 사람일 수 있다 (로드맵 원칙 5)."""
    written = 0
    for name, extra in _RECORD_COLLECTIONS:
        coll = db[name]
        cursor = coll.find({**_absent(OWNER_FIELD), **extra}, {"updated_by": 1})
        values = {d["_id"]: person_owner(d.get("updated_by")) async for d in cursor}
        written += await _write(coll, OWNER_FIELD, values, _absent(OWNER_FIELD))
    return written


async def _fill_skills(db: AsyncDatabase) -> int:
    """Skill 은 첫 리비전을 쓴 사람에서 채운다. 첫 리비전은 Skill 마다가 아니라 한 번에 읽는다."""
    skills, revisions = db[SKILLS], db[SKILL_REVISIONS]
    ids = [d["_id"] async for d in skills.find(_absent(OWNER_FIELD), {"_id": 1})]
    if not ids:
        return 0
    pipeline: list[dict[str, Any]] = [
        {"$match": {"skill_id": {"$in": ids}}},
        {"$sort": {"revision": ASCENDING}},
        {"$group": {"_id": "$skill_id", "created_by": {"$first": "$created_by"}}},
    ]
    first = {d["_id"]: d.get("created_by") async for d in await revisions.aggregate(pipeline)}
    values = {i: person_owner(first.get(i)) for i in ids}
    return await _write(skills, OWNER_FIELD, values, _absent(OWNER_FIELD))


async def _source_owners(
    db: AsyncDatabase, items: list[HubItem]
) -> dict[str, dict[str, str | None]]:
    """종류 → (원본 id → 원본의 소유자). 게시한 항목의 원본을 종류마다 한 번에 읽는다. 없는 원본은
    결과에 없다."""
    wanted: dict[str, set[str]] = defaultdict(set)
    for item in items:
        if item.owner_source_id:
            wanted[item.kind].add(item.owner_source_id)
    out: dict[str, dict[str, str | None]] = {}
    for kind, ids in wanted.items():
        cursor = db[_SOURCE_COLLECTIONS[kind]].find({"_id": {"$in": list(ids)}}, {OWNER_FIELD: 1})
        out[kind] = {d["_id"]: d.get(OWNER_FIELD) async for d in cursor}
    return out


async def _fill_hub_items(db: AsyncDatabase) -> int:
    """`created_by` 가 없는 항목 가운데 소유자를 찾은 것만 쓴다. 나머지는 쓰지 않고 다음 시작에
    다시 본다. 게시한 항목은 원본의 소유자이고, 그 밖은 항목에 적힌 소유자(header 항목의 값을
    입력한 사람)다. 주인 테넌트가 없는 플랫폼 항목과 이 판이 모르는 종류는 건너뛴다."""
    coll = db[HUB_ITEMS]
    missing = {"created_by": None}
    query = {**missing, "tenant": {"$nin": ["", None]}, "kind": {"$in": sorted(HUB_KINDS)}}
    items = [HubItem.from_doc(d) async for d in coll.find(query)]
    sources = await _source_owners(db, items)
    values: dict[Any, str | None] = {}
    for item in items:
        if item.kind in OWNER_SOURCE_FIELDS:
            owner = sources.get(item.kind, {}).get(item.owner_source_id or "")
        else:
            owner = item.recorded_owner
        if owner is not None:
            values[item.id] = owner
    return await _write(coll, "created_by", values, missing)


async def fill_owners(db: AsyncDatabase) -> dict[str, int]:
    """시작 단계 (5.7절). 여섯 종류, Skill, 허브 항목의 순서다. 게시한 허브 항목이 원본의 채운
    소유자를 읽어야 하기 때문이다. 종류마다 쓴 문서 수를 돌려준다."""
    counts = {
        "records": await _fill_records(db),
        "skills": await _fill_skills(db),
        "hub_items": await _fill_hub_items(db),
    }
    if any(counts.values()):
        logger.info("owners filled: %s", counts)
    return counts


class OwnerFill:
    """시작 단계의 소유자 채우기 (5.7절). `Services.start` 가 서빙하기 전에 부른다."""

    def __init__(self, db: AsyncDatabase):
        self.db = db

    async def run(self) -> dict[str, int]:
        return await fill_owners(self.db)
