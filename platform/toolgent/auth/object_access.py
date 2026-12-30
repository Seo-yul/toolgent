"""여섯 종류의 소유자와 접근 기록, 그리고 여덟 종류의 소유자 규칙 (P91 5.1~5.4절, D121).

Agent·Gateway·MCP Server·Backend API·Data Service·Knowledge Base 는 최상위 칸 `owner`(사람의 sub
또는 None)와 `access{manage, use}` 를 갖는다(`OwnedRecord`). 둘 다 정의와 리비전 밖이라 편집·
배포·롤백이 바꾸지 않고 제 라우트만 쓴다. 판정은 라우터의 scope 검사 뒤에서만 뜻이 있고
scope 를 좁힐 뿐 넓히지 않는다. 그래서 viewer 인 소유자도 배포하지 못한다.

허브 항목과 Skill 은 정책을 `hub_access.can` 으로 그대로 판정한다 (5.2절). 여기서는 소유자를
바꾸고 정책을 고칠 수 있는 사람(`may_change_owner`, 5.3절)만 여덟 종류가 함께 쓴다.

전부 순수 함수라 표로 테스트한다. 멤버인지와 이름은 부르는 쪽이 `services/people.py` 로 찾는다.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

from toolgent.auth import rbac
from toolgent.auth.hub_access import check_roles, dedupe, holds_role, roles_or_groups_match
from toolgent.auth.principal import Membership, Principal
from toolgent.auth.service_token import is_person_sub
from toolgent.errors import ServiceError

ObjectAction = Literal["manage", "use"]
OBJECT_ACTIONS: tuple[ObjectAction, ...] = ("manage", "use")
# 목록의 칸(roles, groups, people) 하나가 담는 주체의 수 (5.2절)
MAX_SUBJECTS = 50

# 목록이 비었을 때의 최소 role. 편집은 developer, 대화는 viewer 이상이다
DEFAULT_MIN_ROLE: dict[str, str] = {"manage": rbac.DEVELOPER, "use": rbac.VIEWER}
# 동작 a 는 여기 나열된 목록 가운데 하나만 맞으면 된다. 편집하는 사람은 대화도 한다
IMPLIED_BY: dict[str, tuple[ObjectAction, ...]] = {"manage": ("manage",), "use": ("use", "manage")}

# 소유자를 넘기고 기록을 고치는 소유자가 그 객체의 테넌트에서 함께 가져야 하는 쓰기 scope (5.3절).
# Data Service 는 라우터가 `mcp:*` 를 쓴다
WRITE_SCOPES: dict[str, str] = {
    "agent": "agent:write",
    "gateway": "gateway:write",
    "mcp_server": "mcp:write",
    "backend_api": "backend:write",
    "data_service": "mcp:write",
    "knowledge_base": "knowledge:write",
    "skill": "skill:write",
    "hub_item": "hub:write",
}
# `use` 목록을 받는 종류. Gateway 의 호출자는 P91b 다
USE_KINDS: frozenset[str] = frozenset({"agent"})

# 거절 응답의 동작. 소유자와 기록을 바꾸는 라우트는 `owner` 다
OWNER_ACTION = "owner"


def person_owner(sub: str | None) -> str | None:
    """sub 가 사람이면 그 sub, 아니면 None 이다 (5.1절). 서비스(`svc:`)와 서비스 어카운트(`sa:`)가
    만든 객체는 소유자가 없다. 만들 때와 시작할 때 채우는 소유자, 그리고 허브 항목의 소유자다."""
    return sub if sub is not None and is_person_sub(sub) else None


class ObjectAccessError(ServiceError):
    """기록 저장과 판정의 거절. 모양이 서비스 오류와 같아 전역 처리기가 같은 응답으로 낸다."""


class ObjectSubjects(BaseModel):
    """동작 하나의 목록. 세 칸은 OR 다. 셋 다 비면 그 동작의 기본 role 이다 (5.2절).

    저장된 문서를 읽는 모델이라 모르는 칸을 버리고 읽는다. 뒤 판(P91b)이 칸을 더해도 앞 판이 그
    Agent 를 읽지 못해 멈추지 않는다. 요청 본문은 `ObjectAccessIn` 이 모르는 칸을 거절한다."""

    model_config = ConfigDict(extra="ignore")

    roles: list[str] = Field(default_factory=list)
    groups: list[str] = Field(default_factory=list)
    people: list[str] = Field(default_factory=list)

    @property
    def empty(self) -> bool:
        return not self.roles and not self.groups and not self.people


class ObjectAccess(BaseModel):
    """여섯 종류의 `access`. 새 문서는 빈 기록으로 시작하고 복제본도 그렇다 (5.2절)."""

    model_config = ConfigDict(extra="ignore")

    manage: ObjectSubjects = Field(default_factory=ObjectSubjects)
    use: ObjectSubjects = Field(default_factory=ObjectSubjects)

    def subjects(self, action: ObjectAction) -> ObjectSubjects:
        return self.manage if action == "manage" else self.use

    def people(self) -> list[str]:
        """두 목록이 이름 댄 사람. 처음 나온 순서이고 겹치지 않는다."""
        return dedupe([*self.manage.people, *self.use.people])


class OwnedRecord(BaseModel):
    """여섯 종류의 문서가 함께 갖는 소유자와 접근 기록 (5.1·5.2절). 정의와 리비전 밖이라 편집·
    배포·롤백이 바꾸지 않고 제 라우트만 쓴다. 앞 판은 두 칸을 모르는 칸으로 버리고 읽는다."""

    owner: str | None = None
    access: ObjectAccess = Field(default_factory=ObjectAccess)


# 정의 쪽 저장과 배포 쪽 저장이 쓰지 않는 두 칸. 인스턴스 저장소의 `OWN_UPDATE_FIELDS` 가 된다
OWNED_FIELDS: frozenset[str] = frozenset(OwnedRecord.model_fields)


class ObjectSubjectsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    roles: list[str] = Field(default_factory=list, max_length=MAX_SUBJECTS)
    groups: list[str] = Field(default_factory=list, max_length=MAX_SUBJECTS)
    people: list[str] = Field(default_factory=list, max_length=MAX_SUBJECTS)


class ObjectAccessIn(BaseModel):
    """`PUT /api/{kind}/{id}/access` 의 본문. 보낸 목록 전체로 기록을 바꾼다."""

    model_config = ConfigDict(extra="forbid")

    manage: ObjectSubjectsIn = Field(default_factory=ObjectSubjectsIn)
    use: ObjectSubjectsIn = Field(default_factory=ObjectSubjectsIn)


class OwnerIn(BaseModel):
    """`PUT /api/{kind}/{id}/owner` 의 본문. 받는 사람의 sub 다."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    sub: str = Field(min_length=1)


class Owned(Protocol):
    """판정에 필요한 객체의 면. 여섯 종류의 문서가 만족한다."""

    tenant: str
    owner: str | None
    access: ObjectAccess


def is_owner(principal: Principal, owner: str | None) -> bool:
    return owner is not None and principal.sub == owner


def _matches(principal: Principal, tenant: str, action: ObjectAction, s: ObjectSubjects) -> bool:
    # 세 칸이 모두 비어야 기본 role 이다. 허브 정책의 빈 조건(`empty_subjects`)은 people 을 모른다
    if s.empty:
        return holds_role(principal, tenant, DEFAULT_MIN_ROLE[action])
    return principal.sub in s.people or roles_or_groups_match(principal, tenant, s.roles, s.groups)


def can_act(principal: Principal, obj: Owned, action: ObjectAction) -> bool:
    """principal 이 obj 의 테넌트에서 action 을 할 수 있는가 (5.2절). 소유자, 그 테넌트의
    tenant-admin 과 platform-admin, 그리고 그 동작의 목록(`use` 는 `manage` 목록도)에 맞는 사람이다.
    멤버가 아니면 소유자라도 지나지 못한다."""
    tenant = obj.tenant
    if not principal.is_member(tenant):
        return False
    if is_owner(principal, obj.owner) or principal.is_tenant_admin(tenant):
        return True
    return any(_matches(principal, tenant, a, obj.access.subjects(a)) for a in IMPLIED_BY[action])


class MembershipRow(Protocol):
    """소속 줄 하나의 면. 저장된 소속(`store/memberships.py` `Membership`)이 만족한다."""

    tenant: str
    role: str


def person_principal(
    sub: str, rows: Iterable[MembershipRow], groups: Iterable[str] | None
) -> Principal:
    """요청 밖에서 사람 sub 를 판정할 주체 (5.5절). 턴 위임, 실행 소스, Agent 호출은 사람을 sub 로만
    안다. role 은 지금의 소속 줄이고 platform-admin 의 `*` 줄도 든다. 요청의 주체와 같은 규칙이다.
    그룹은 oidc 모드의 사람 기록(`store/idp_people.py`)이 든 것이다. 그룹을 모르면(local 모드,
    기록이 없거나 비웠다) 그룹으로는 맞지 않는다."""
    return Principal(
        sub=sub,
        groups=list(groups or ()),
        memberships=[Membership(r.tenant, r.role) for r in rows],
    )


def require_act(principal: Principal, obj: Owned, action: ObjectAction) -> None:
    """`can_act` 가 아니면 403 `forbidden` 이다. 허브 라우트의 거절과 같은 모양이다."""
    if not can_act(principal, obj, action):
        raise ObjectAccessError(
            403, "forbidden", f"you may not {action} this resource", action=action
        )


def may_change_owner(
    principal: Principal, *, tenant: str, obj_tenant: str, owner: str | None, kind: str
) -> bool:
    """요청 테넌트 tenant 에서 obj_tenant 의 객체 owner 를 넘기고 그 기록(허브 항목과 Skill 은
    정책)을 고칠 수 있는가 (5.3절). 다른 테넌트의 문맥에서는 아무도 바꾸지 못한다. 공유로 보이는
    다른 테넌트의 항목도 그렇다. 그 테넌트의 tenant-admin 과 platform-admin, 그리고 그 테넌트에서
    종류의 쓰기 scope 를 가진 소유자다. 소유자가 없는 객체는 관리자만 바꾼다."""
    if tenant != obj_tenant:
        return False
    if principal.is_tenant_admin(obj_tenant):
        return True
    return is_owner(principal, owner) and WRITE_SCOPES[kind] in principal.scopes_in(obj_tenant)


def require_owner_change(
    principal: Principal, *, tenant: str, obj_tenant: str, owner: str | None, kind: str
) -> None:
    """`may_change_owner` 가 아니면 소유자 규칙의 거절(`owner_refused`)이다."""
    if not may_change_owner(
        principal, tenant=tenant, obj_tenant=obj_tenant, owner=owner, kind=kind
    ):
        raise owner_refused()


def owner_refused() -> ObjectAccessError:
    """소유자 규칙의 거절이다. 403 `forbidden` 이고 `action` 은 `owner` 다 (5.3절). 객체 라우트와
    허브 항목의 정책 라우트가 같은 모양으로 거절한다."""
    return ObjectAccessError(
        403, "forbidden", "only the owner and tenant-admins can change this", action=OWNER_ACTION
    )


def permissions(principal: Principal, obj: Owned, kind: str) -> dict[str, bool]:
    """여섯 종류 응답의 `permissions`. 화면이 버튼을 이것으로 그린다 (5.2절, 5.8절). 여섯 종류는
    요청 테넌트의 문서만 읽으므로 그 테넌트가 객체의 테넌트다."""
    return {
        "manage": can_act(principal, obj, "manage"),
        "use": can_act(principal, obj, "use"),
        "owner": may_change_owner(
            principal, tenant=obj.tenant, obj_tenant=obj.tenant, owner=obj.owner, kind=kind
        ),
    }


def validate_record(
    new: ObjectAccessIn, *, kind: str, current: ObjectAccess, members: Collection[str]
) -> ObjectAccess:
    """저장할 기록을 검증해 정규화한 사본을 돌려준다 (5.2절, 5.4절).

    - roles 는 `rbac.ROLES` 안의 값이다 (422 `invalid_role`)
    - `use` 를 받지 않는 종류가 `use` 를 보내면 422 `use_unsupported` 다
    - 새로 이름 댄 사람은 그 테넌트의 멤버여야 한다 (422 `unknown_person`). 지금 기록에 있던
      사람은 나갔어도 그대로 두고, 그 사람은 아무것도 지나지 못한다. 서비스(`svc:`)와 서비스
      어카운트(`sa:`)의 sub 는 사람이 아니라 언제나 거절한다"""
    out = ObjectAccess()
    known = set(current.people())
    for action in OBJECT_ACTIONS:
        s = new.manage if action == "manage" else new.use
        roles, groups, people = dedupe(s.roles), dedupe(s.groups), dedupe(s.people)
        if action == "use" and kind not in USE_KINDS and (roles or groups or people):
            raise ObjectAccessError(
                422, "use_unsupported", "this resource does not take a use list yet", kind=kind
            )
        check_roles(action, roles, ObjectAccessError)
        unknown = [
            p for p in people if not is_person_sub(p) or (p not in known and p not in members)
        ]
        if unknown:
            raise ObjectAccessError(
                422,
                "unknown_person",
                "some people are not members of this tenant",
                people=unknown,
            )
        setattr(out, action, ObjectSubjects(roles=roles, groups=groups, people=people))
    return out


def check_new_owner(sub: str, roles: Mapping[str, str]) -> None:
    """받는 사람은 그 테넌트의 developer 이상인 멤버이고 사람이어야 한다 (5.3절, 422
    `invalid_owner`). roles 는 그 테넌트의 소속 줄(sub → role)이다."""
    role = roles.get(sub)
    if not is_person_sub(sub) or role is None or not rbac.role_at_least(role, rbac.DEVELOPER):
        raise ObjectAccessError(
            422,
            "invalid_owner",
            "the new owner must be a member of this tenant with the developer role or above",
            sub=sub,
        )
