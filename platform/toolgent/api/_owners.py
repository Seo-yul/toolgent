"""소유자와 접근 기록의 라우트와 응답 칸 (P91 5.1~5.4절, D121).

여섯 종류(Agent, Gateway, MCP Server, Backend API, Data Service, Knowledge Base)는
`PUT /{kind}/{id}/owner` 와 `PUT /{kind}/{id}/access` 를 같은 꼴로 갖는다. 라우터마다
`mount_owner_routes` 로 붙인다. 응답은 라우터가 `owners_for(KIND)` 로 받는 `Owners` 가 `owner`·
`access`·`people`·`permissions` 를 붙인다. 허브 항목의 소유자 줄은 `HubOwners` 가, Skill 의 것은
`owner_refs` 가 짓는다. 다른 테넌트가 공유한 항목과 Skill 의 소유자는 그 테넌트의 사람이라 답하지
않는다(`null`).

여덟 종류의 소유자 라우트는 `checked_owner` 로 판정한다. 목록이 쓰기와 대화를 막는 것은 5.5절과
5.6절이다. 두 라우트 모두 비서의 도구가 아니다 (`services/assistant/catalog.py` `EXCLUDED`).
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Awaitable, Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import Annotated, Any, Protocol

from fastapi import APIRouter, Depends, Path, Request, params

from toolgent.api.deps import Tenant, User
from toolgent.api.schemas.owners import OwnershipOut
from toolgent.auth.hub_access import can
from toolgent.auth.object_access import (
    ObjectAccessIn,
    ObjectAction,
    Owned,
    OwnerIn,
    check_new_owner,
    may_change_owner,
    permissions,
    require_act,
    require_owner_change,
    validate_record,
)
from toolgent.auth.principal import Principal
from toolgent.errors import error, save_missed
from toolgent.services.hub import HubService
from toolgent.services.people import PeopleDirectory
from toolgent.store.base import read_after_miss
from toolgent.store.hub import AGENT_KIND, OWNER_SOURCE_FIELDS, PUBLISHED_KIND, HubItem
from toolgent.store.instances import SourceRecord


class OwnedDoc(Owned, Protocol):
    """여섯 종류의 문서 가운데 이 모듈이 읽는 면. 판정의 면(`Owned`)에 id 와 이름을 더한다."""

    id: str
    name: str


def get_people(request: Request) -> PeopleDirectory:
    """요청 하나의 사람 찾기. 같은 요청의 의존은 같은 사본을 받아 소속 줄을 한 번만 읽는다."""
    return request.app.state.people.per_request()


People = Annotated[PeopleDirectory, Depends(get_people)]


def _block(
    doc: OwnedDoc, refs: dict[str, dict[str, Any]], principal: Principal, kind: str
) -> dict[str, Any]:
    return {
        "owner": refs.get(doc.owner) if doc.owner else None,
        "access": doc.access.model_dump(mode="json"),
        "people": [refs[s] for s in doc.access.people() if s in refs],
        "permissions": permissions(principal, doc, kind),
    }


async def owned_blocks(
    people: PeopleDirectory, principal: Principal, kind: str, docs: Sequence[OwnedDoc]
) -> dict[str, dict[str, Any]]:
    """문서 id → 응답에 붙일 네 칸. 이름은 테넌트마다 한 번 찾는다."""
    by_tenant: dict[str, list[OwnedDoc]] = defaultdict(list)
    for d in docs:
        by_tenant[d.tenant].append(d)
    out: dict[str, dict[str, Any]] = {}
    for tenant, group in by_tenant.items():
        subs = [s for d in group for s in (d.owner, *d.access.people()) if s]
        refs = await people.refs(tenant, subs)
        for d in group:
            out[d.id] = _block(d, refs, principal, kind)
    return out


class Owners:
    """요청 하나가 한 종류의 응답에 소유자 칸을 붙인다. 라우터가 `owners_for(KIND)` 로 받는다."""

    def __init__(self, people: PeopleDirectory, principal: Principal, kind: str):
        self.people = people
        self.principal = principal
        self.kind = kind

    async def one(self, out: dict[str, Any], doc: OwnedDoc) -> dict[str, Any]:
        blocks = await owned_blocks(self.people, self.principal, self.kind, [doc])
        return {**out, **blocks[doc.id]}

    async def many(
        self, outs: Iterable[dict[str, Any]], docs: Sequence[OwnedDoc]
    ) -> list[dict[str, Any]]:
        blocks = await owned_blocks(self.people, self.principal, self.kind, docs)
        return [{**o, **blocks[d.id]} for o, d in zip(outs, docs, strict=True)]


def owners_for(kind: str) -> Any:
    """kind 의 `Owners` 를 주는 의존의 주석. 라우터가 모듈에서 한 번 만든다
    (`AgentOwners = owners_for(KIND)`)."""

    def owners(people: People, principal: User) -> Owners:
        return Owners(people, principal, kind)

    return Annotated[Owners, Depends(owners)]


async def owner_refs(
    people: PeopleDirectory, tenant: str, owners: Sequence[tuple[str, str | None]]
) -> list[dict[str, Any] | None]:
    """(객체의 테넌트, 소유자 sub) 마다 소유자 줄 `{sub, name, member}`. 허브 항목과 Skill 의
    응답이 쓴다. 요청 테넌트 tenant 의 객체만 찾고, 다른 테넌트가 공유한 객체는 None 이다. 그
    테넌트의 사람 이름을 다른 테넌트에 내보이지 않는다 (5.1절). 소유자가 없어도 None 이다."""
    refs = await people.refs(tenant, [sub for t, sub in owners if t == tenant and sub])
    return [refs.get(sub) if t == tenant and sub else None for t, sub in owners]


async def checked_owner(
    people: PeopleDirectory,
    principal: Principal,
    body: OwnerIn,
    *,
    tenant: str,
    obj_tenant: str,
    owner: str | None,
    kind: str,
) -> str:
    """소유자를 넘기는 요청을 판정하고 받는 사람의 sub 을 돌려준다 (5.3절). 넘기는 사람은 소유자
    규칙(`require_owner_change`, 403)을, 받는 사람은 그 테넌트의 developer 이상인 멤버
    (`check_new_owner`, 422 `invalid_owner`)를 지나야 한다. 여덟 종류가 함께 쓴다."""
    require_owner_change(principal, tenant=tenant, obj_tenant=obj_tenant, owner=owner, kind=kind)
    check_new_owner(body.sub, await people.roles(obj_tenant))
    return body.sub


# -- 허브 항목의 소유자 ---------------------------------------------------------------------


class HubSources:
    """요청 하나가 게시한 MCP Server·Gateway·Agent 의 항목(`OWNER_SOURCE_FIELDS`)이 가리키는
    원본을 종류마다 한 번에 읽는다 (5.1절, 5.2절). 항목의 소유자 줄과 manage 판정이 같은 읽기를
    쓴다. 같은 요청의 의존은 같은 사본을 받는다. 라우트가 `HubSourcesDep` 로 받는다."""

    def __init__(self, request: Request):
        state = request.app.state
        self._stores = {
            "internal": state.mcp_servers,
            PUBLISHED_KIND: state.gateways,
            AGENT_KIND: state.agents,
        }
        # (종류, 원본 id) → 원본. 원본이 없으면 None 이다
        self._found: dict[tuple[str, str], SourceRecord | None] = {}

    async def load(self, items: Iterable[HubItem]) -> None:
        """items 가운데 아직 읽지 않은 원본을 종류마다 한 번에 읽는다."""
        wanted: dict[str, set[str]] = defaultdict(set)
        for item in items:
            source_id = item.owner_source_id
            if source_id and (item.kind, source_id) not in self._found:
                wanted[item.kind].add(source_id)
        for kind, ids in wanted.items():
            found = await self._stores[kind].records_of(ids)
            for source_id in ids:
                self._found[(kind, source_id)] = found.get(source_id)

    def of(self, item: HubItem) -> SourceRecord | None:
        """`load` 로 읽은 item 의 원본. 게시한 항목이 아니거나 원본이 지워졌으면 None 이다. 읽지
        않은 원본을 물으면 KeyError 다. 판정이 원본 없이 항목의 정책만 보고 넘어가지 않게 한다."""
        source_id = item.owner_source_id
        return self._found[(item.kind, source_id)] if source_id else None

    async def one(self, item: HubItem) -> SourceRecord | None:
        await self.load([item])
        return self.of(item)


HubSourcesDep = Annotated[HubSources, Depends(HubSources)]


class HubOwners:
    """요청 하나가 허브 항목 응답에 소유자 줄을 붙인다. 라우트가 `HubOwnersDep` 로 받는다.
    게시한 항목의 원본은 `sources` 로 읽으므로 응답의 manage 판정이 다시 읽지 않는다."""

    def __init__(self, people: People, tenant: Tenant, sources: HubSourcesDep):
        self.people = people
        self.tenant = tenant
        self.sources = sources

    async def subs(self, items: Sequence[HubItem]) -> dict[str, str | None]:
        """요청 테넌트의 항목 id → 소유자 sub. 다른 테넌트의 항목은 없다. 게시한 항목은 원본의
        소유자다 (5.1절). 소유자를 넘기다 두 저장 사이에서 멈췄어도 답은 원본을 따른다. 원본이
        없으면 항목에 적힌 소유자다. 원본은 다른 테넌트의 항목 것까지 읽어 둔다."""
        await self.sources.load(items)
        out: dict[str, str | None] = {}
        for item in items:
            if item.tenant != self.tenant:
                continue
            source = self.sources.of(item)
            out[item.id] = source.owner if source is not None else item.recorded_owner
        return out

    async def sub(self, item: HubItem) -> str | None:
        return (await self.subs([item])).get(item.id)

    async def refs(self, items: Sequence[HubItem]) -> dict[str, dict[str, Any] | None]:
        """항목 id → 소유자 줄. 소유자가 없거나 다른 테넌트의 항목이면 None 이다."""
        subs = await self.subs(items)
        rows = [(i.tenant, subs.get(i.id)) for i in items]
        refs = await owner_refs(self.people, self.tenant, rows)
        return {i.id: ref for i, ref in zip(items, refs, strict=True)}

    async def one(self, item: HubItem) -> dict[str, Any] | None:
        return (await self.refs([item]))[item.id]


HubOwnersDep = Annotated[HubOwners, Depends(HubOwners)]


def item_owner_permission(
    principal: Principal, tenant: str, item: HubItem, owner: str | None
) -> bool:
    """허브 항목 응답의 `permissions.owner`이자 정책 라우트(`PUT /hub/{id}/access`)의 판정 (5.3절).
    그 항목 테넌트의 소유자 owner(hub:write 를 가진 동안)와 tenant-admin, platform-admin 이다.
    게시한 항목의 소유자는 원본의 것이고, 그 항목을 넘기는 것은 원본의 소유자 라우트다
    (`owner_follows_source`). 테넌트 없는 플랫폼 항목은 소유자가 없고 지금처럼 정책의 manage 를
    지나는 platform-admin 이 고친다 (P39b 13절)."""
    if not item.tenant:
        return can(principal, tenant, item, "manage")
    return may_change_owner(
        principal, tenant=tenant, obj_tenant=item.tenant, owner=owner, kind="hub_item"
    )


def require_item_owner(principal: Principal, tenant: str, item: HubItem, owner: str | None) -> None:
    """`item_owner_permission` 이 아니면 소유자 규칙과 같은 403 `forbidden` 이고 `action` 은
    `owner` 다. 플랫폼 항목에서 manage 가 없는 사람은 테넌트가 다르므로 그 규칙이 거절한다."""
    if not item.tenant and can(principal, tenant, item, "manage"):
        return
    require_owner_change(
        principal, tenant=tenant, obj_tenant=item.tenant, owner=owner, kind="hub_item"
    )


def owner_follows_source(item: HubItem) -> None:
    """게시한 객체의 항목은 원본의 소유자를 따른다 (5.1절). 원본을 넘기면 함께 바뀐다."""
    if item.kind in OWNER_SOURCE_FIELDS:
        raise error(
            409,
            "owner_follows_source",
            "this hub item follows the owner of the resource it publishes; transfer that "
            "resource instead",
            kind=item.kind,
        )
    if not item.tenant:
        raise error(422, "owner_unsupported", "platform hub items have no owner")


# -- 라우트 -------------------------------------------------------------------------------


class OwnedStore(Protocol):
    """두 라우트가 쓰는 스토어의 면. 여섯 종류의 스토어가 만족한다."""

    async def get(self, doc_id: str, tenant: str | None = None) -> Any: ...

    async def save_edit(self, doc: Any, names: set[str]) -> bool: ...


def _never(_doc: Any) -> bool:
    return False


@dataclass(frozen=True)
class OwnedKind:
    """라우터 하나가 두 라우트를 붙일 때 주는 것.

    - kind: `object_access.WRITE_SCOPES` 의 키이고 감사 action 의 이름이 된다
    - id_param: 경로 인자의 이름. 그 라우터의 다른 라우트와 같다(`agent_id`)
    - read: 라우트의 scope. 소유자 규칙이 쓰기 scope 와 tenant-admin 을 따로 본다
    - load: (request, tenant, id) → 문서. 없으면 그 라우터의 404 다
    - store: request → 문서의 스토어
    - deleting: 다시 읽은 문서가 삭제 중인가. 저장이 빗나간 까닭을 가른다
    - published: 게시 항목을 가진 종류면 (request, 문서) → 그 항목들. 소유자를 넘기면 항목의
      `created_by` 를 원본의 소유자로 쓴다 (5.3절)"""

    kind: str
    id_param: str
    read: params.Depends
    load: Callable[[Request, str, str], Awaitable[Any]]
    store: Callable[[Request], OwnedStore]
    deleting: Callable[[Any], bool] = _never
    published: Callable[[Request, Any], Awaitable[list[HubItem]]] | None = None

    @property
    def label(self) -> str:
        """오류 문장의 이름(`mcp server`)."""
        return self.kind.replace("_", " ")


async def _save(spec: OwnedKind, store: OwnedStore, doc: OwnedDoc, names: set[str]) -> None:
    """읽은 `seq` 일 때만 names 칸만 쓴다 (P68 2절). 맞지 않으면 다시 읽어 404, 409 `deleting`,
    409 `revision_conflict` 가운데 하나다."""
    if await store.save_edit(doc, names):
        return
    fresh, deleting = await read_after_miss(lambda: store.get(doc.id), spec.deleting)
    raise save_missed(error, spec.label, doc.name, found=fresh is not None, deleting=deleting)


async def _follow_source(
    request: Request,
    published: Callable[[Request, Any], Awaitable[list[HubItem]]],
    store: OwnedStore,
    doc: OwnedDoc,
) -> OwnedDoc:
    """원본을 쓴 뒤 다시 읽어, 그 지금 소유자를 게시 항목의 `created_by` 에 쓴다 (5.3절). 다른
    요청이 그사이 원본을 넘겼어도 항목은 원본을 따른다. 원본만 쓰고 멈췄으면 같은 요청을 다시 보내
    끝낸다. 다시 읽은 원본을 돌려준다."""
    fresh = await store.get(doc.id) or doc
    hub: HubService = request.app.state.hub_service
    await hub.follow_source_owner(await published(request, fresh), fresh.owner)
    return fresh


# `judged` 가 만든 의존에 다는 표시. 라우트 목록 시험이 쓰는 라우트마다 이것을 찾는다 (5.2절)
JUDGED_MARK = "__object_judgment__"


def judged(spec: OwnedKind, action: ObjectAction) -> params.Depends:
    """라우트의 객체에 action 을 할 수 있는지 판정하는 의존 (5.2절, 5.5절, 5.6절).

    경로 인자(`spec.id_param`)의 객체를 요청 테넌트에서 읽고(없으면 그 라우터의 404)
    `require_act` 한다. 안 되면 403 `forbidden` 이고 `action` 을 싣는다. 판정한 문서를 돌려주므로
    핸들러가 `doc: Annotated[Agent, judged(AGENT, "manage")]` 로 받아 다시 읽지 않을 수 있다.
    미리 보기 라우트는 경로의 id 가 원본 Agent 라서 원본의 `manage` 를 이것으로 판정한다."""

    async def judge(request: Request, tenant: Tenant, user: User, object_id: str) -> Any:
        doc = await spec.load(request, tenant, object_id)
        require_act(user, doc, action)
        return doc

    judge.__name__ = f"judge_{spec.kind}_{action}"
    # 경로 인자를 라우터의 이름으로 받는다 (`mount_owner_routes` 와 같은 까닭)
    judge.__annotations__["object_id"] = Annotated[str, Path(alias=spec.id_param)]
    setattr(judge, JUDGED_MARK, (spec.kind, action))
    return Depends(judge)


def mount_owner_routes(router: APIRouter, spec: OwnedKind) -> None:
    """`PUT /{id}/owner` 와 `PUT /{id}/access` 를 router 에 붙인다. 경로 인자는 그 라우터의 다른
    라우트와 같은 이름(`spec.id_param`)이다. 핸들러 이름이 감사 action
    (`set_agent_owner`, `set_agent_access`)이다."""

    async def set_owner(
        request: Request,
        tenant: Tenant,
        user: User,
        people: People,
        object_id: str,
        body: OwnerIn,
    ) -> dict[str, Any]:
        doc = await spec.load(request, tenant, object_id)
        sub = await checked_owner(
            people,
            user,
            body,
            tenant=tenant,
            obj_tenant=doc.tenant,
            owner=doc.owner,
            kind=spec.kind,
        )
        store = spec.store(request)
        if sub != doc.owner:
            doc.owner = sub
            await _save(spec, store, doc, {"owner"})
        if spec.published is not None:
            doc = await _follow_source(request, spec.published, store, doc)
        return await Owners(people, user, spec.kind).one({"id": doc.id}, doc)

    async def set_access(
        request: Request,
        tenant: Tenant,
        user: User,
        people: People,
        object_id: str,
        body: ObjectAccessIn,
    ) -> dict[str, Any]:
        doc = await spec.load(request, tenant, object_id)
        require_owner_change(
            user, tenant=tenant, obj_tenant=doc.tenant, owner=doc.owner, kind=spec.kind
        )
        record = validate_record(
            body, kind=spec.kind, current=doc.access, members=await people.roles(doc.tenant)
        )
        if record != doc.access:
            doc.access = record
            await _save(spec, spec.store(request), doc, {"access"})
        return await Owners(people, user, spec.kind).one({"id": doc.id}, doc)

    set_owner.__name__ = f"set_{spec.kind}_owner"
    set_access.__name__ = f"set_{spec.kind}_access"
    for name, handler in (("owner", set_owner), ("access", set_access)):
        # 경로 인자를 라우터의 이름으로 받는다. 이 모듈의 주석은 글자라(`from __future__ import
        # annotations`) 클로저의 spec 을 읽지 못하므로 실제 타입을 넣는다
        handler.__annotations__["object_id"] = Annotated[str, Path(alias=spec.id_param)]
        router.put(
            f"/{{{spec.id_param}}}/{name}",
            response_model=OwnershipOut,
            dependencies=[spec.read],
        )(handler)
