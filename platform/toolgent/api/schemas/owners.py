"""소유자와 접근 기록의 응답 (P91 5.1~5.4절).

여섯 종류(Agent, Gateway, MCP Server, Backend API, Data Service, Knowledge Base)의 응답은
`OwnedFields` 의 네 칸을 함께 싣는다. 허브 항목과 Skill 의 응답은 `owner` 하나와
`permissions.owner` 를 싣는다.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict

from toolgent.api.schemas import REQUIRED_DEFAULTS
from toolgent.auth.object_access import ObjectAccess, ObjectSubjects


class PersonRefOut(BaseModel):
    """소유자나 목록에 든 사람. name 은 지금 이름이고 찾지 못하면 sub 다. member 가 거짓이면 그
    사람은 테넌트에서 나갔다."""

    model_config = ConfigDict(extra="forbid")

    sub: str
    name: str
    member: bool


class ObjectSubjectsOut(ObjectSubjects):
    model_config = REQUIRED_DEFAULTS


class ObjectAccessOut(ObjectAccess):
    """여섯 종류의 접근 기록. 입력(`ObjectAccessIn`)과 같은 모양이라 화면이 받은 그대로 고쳐
    보낸다. people 은 sub 이고 이름은 응답의 `people` 에 있다."""

    model_config = REQUIRED_DEFAULTS

    manage: ObjectSubjectsOut
    use: ObjectSubjectsOut


class ObjectPermissionsOut(BaseModel):
    """요청 주체가 이 객체에 할 수 있는 것. owner 는 소유자를 넘기고 기록을 고치는 것이다."""

    model_config = ConfigDict(extra="forbid")

    manage: bool
    use: bool
    owner: bool


class OwnedFields(BaseModel):
    """여섯 종류의 응답이 함께 싣는 칸 (5.1·5.2절). model_config 는 상속하는 응답 모델이 정한다.
    저장 모델을 상속하는 응답은 이것을 앞에 두어 저장된 두 칸(`owner`, `access`)을 덮는다."""

    owner: PersonRefOut | None
    access: ObjectAccessOut
    # 두 목록이 이름 댄 사람. 처음 나온 순서다
    people: list[PersonRefOut]
    permissions: ObjectPermissionsOut


class OwnershipOut(OwnedFields):
    """`PUT /{kind}/{id}/owner` 와 `PUT /{kind}/{id}/access` 의 답."""

    id: str


class TenantPersonOut(BaseModel):
    """`GET /tenants/{tenant}/people` 의 한 줄. 목록에 사람을 고르는 자리다 (5.4절)."""

    model_config = ConfigDict(extra="forbid")

    sub: str
    name: str
    role: str
