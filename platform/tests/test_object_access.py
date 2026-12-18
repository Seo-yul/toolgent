"""P91 5.2·5.3절: 여섯 종류의 접근 기록 판정, 소유자 규칙, 기록 검증의 표."""

from __future__ import annotations

from dataclasses import dataclass, field

import pytest

from toolgent.auth.object_access import (
    ObjectAccess,
    ObjectAccessError,
    ObjectAccessIn,
    can_act,
    check_new_owner,
    may_change_owner,
    permissions,
    validate_record,
)
from toolgent.auth.principal import Membership, Principal


@dataclass
class _Obj:
    tenant: str = "a"
    owner: str | None = "owner-1"
    access: ObjectAccess = field(default_factory=ObjectAccess)


def _obj(owner: str | None = "owner-1", **lists: dict) -> _Obj:
    return _Obj(owner=owner, access=ObjectAccess.model_validate(lists))


def _p(sub: str, *memberships: tuple[str, str], groups: list[str] | None = None) -> Principal:
    return Principal(
        sub=sub, groups=groups or [], memberships=[Membership(t, r) for t, r in memberships]
    )


ADMIN = _p("admin", ("*", "platform-admin"))
TADMIN = _p("ta", ("a", "tenant-admin"))
OWNER = _p("owner-1", ("a", "developer"))
OWNER_VIEWER = _p("owner-1", ("a", "viewer"))
DEV = _p("dev", ("a", "developer"))
VIEWER = _p("view", ("a", "viewer"))
OUTSIDER = _p("owner-1", ("b", "developer"))
GROUPED = _p("g", ("a", "viewer"), groups=["payroll"])


@pytest.mark.parametrize(
    ("obj", "principal", "expected"),
    [
        # 빈 기록은 지금의 role 규칙이다. 편집은 developer, 대화는 viewer 이상이다
        (_obj(), DEV, (True, True)),
        (_obj(), VIEWER, (False, True)),
        # 소유자, tenant-admin, platform-admin 은 언제나 지난다
        (_obj(manage={"people": ["x"]}, use={"people": ["x"]}), OWNER, (True, True)),
        (_obj(manage={"people": ["x"]}, use={"people": ["x"]}), TADMIN, (True, True)),
        (_obj(manage={"people": ["x"]}, use={"people": ["x"]}), ADMIN, (True, True)),
        # 목록에 이름이 있는 사람
        (_obj(manage={"people": ["dev"]}), DEV, (True, True)),
        (_obj(manage={"people": ["x"]}), DEV, (False, True)),
        (_obj(use={"people": ["view"]}), VIEWER, (False, True)),
        (_obj(use={"people": ["x"]}), VIEWER, (False, False)),
        # 편집하는 사람은 대화도 한다. use 가 좁아도 manage 목록이 대화를 연다
        (_obj(manage={"people": ["view"]}, use={"people": ["x"]}), VIEWER, (True, True)),
        # use 가 좁고 manage 가 비면 developer 는 manage 의 기본 role 로 대화한다 (10절)
        (_obj(use={"people": ["x"]}), DEV, (True, True)),
        # role 목록은 그 role 이상이다
        (_obj(manage={"roles": ["tenant-admin"]}), DEV, (False, True)),
        (_obj(use={"roles": ["developer"]}), VIEWER, (False, False)),
        (_obj(use={"roles": ["viewer"]}), VIEWER, (False, True)),
        # 그룹은 토큰의 그룹이다 (oidc 모드)
        (_obj(use={"groups": ["payroll"]}), GROUPED, (False, True)),
        (_obj(use={"groups": ["sales"]}), GROUPED, (False, False)),
        # 소유자 없는 객체는 목록과 관리자만이다
        (_obj(owner=None, manage={"people": ["x"]}), OWNER, (False, True)),
        # 나간 소유자, 다른 테넌트의 같은 sub 는 아무것도 지나지 못한다
        (_obj(), OUTSIDER, (False, False)),
        # viewer 인 소유자도 판정은 지난다. 배포는 라우터의 scope 가 막는다
        (_obj(), OWNER_VIEWER, (True, True)),
    ],
)
def test_can_act(obj: _Obj, principal: Principal, expected: tuple[bool, bool]) -> None:
    assert (can_act(principal, obj, "manage"), can_act(principal, obj, "use")) == expected


def _may(principal: Principal, owner: str | None, kind: str, tenant: str = "a") -> bool:
    return may_change_owner(principal, tenant=tenant, obj_tenant="a", owner=owner, kind=kind)


def test_owner_rule() -> None:
    # 소유자는 그 테넌트에서 종류의 쓰기 scope 를 가질 때만, 관리자는 언제나다
    assert _may(OWNER, "owner-1", "agent")
    assert not _may(OWNER_VIEWER, "owner-1", "agent")
    assert not _may(DEV, "owner-1", "agent")
    assert _may(TADMIN, "owner-1", "hub_item")
    assert _may(ADMIN, None, "skill")
    # 다른 테넌트 문맥에서는 소유자도 관리자도 바꾸지 못한다. 공유로 보이는 항목이 그렇다
    both = _p("owner-1", ("b", "developer"), ("a", "developer"))
    assert _may(both, "owner-1", "skill")
    assert not _may(both, "owner-1", "skill", tenant="b")
    assert not _may(ADMIN, None, "hub_item", tenant="b")
    # 소유자 없는 객체는 관리자만 바꾼다
    assert not _may(DEV, None, "agent")
    assert permissions(VIEWER, _obj(), "agent") == {"manage": False, "use": True, "owner": False}
    assert permissions(OWNER, _obj(), "gateway") == {"manage": True, "use": True, "owner": True}


def _code(exc: pytest.ExceptionInfo[ObjectAccessError]) -> str:
    return exc.value.code


def test_validate_record() -> None:
    body = ObjectAccessIn.model_validate(
        {"manage": {"people": [" dev ", "dev"], "roles": ["developer"]}, "use": {"groups": ["g"]}}
    )
    out = validate_record(body, kind="agent", current=ObjectAccess(), members={"dev"})
    assert out.manage.people == ["dev"] and out.manage.roles == ["developer"]
    assert out.use.groups == ["g"]
    # Gateway 와 나머지 종류는 use 를 받지 않는다 (P91b)
    with pytest.raises(ObjectAccessError) as e:
        validate_record(body, kind="gateway", current=ObjectAccess(), members={"dev"})
    assert _code(e) == "use_unsupported" and e.value.status == 422
    # 모르는 role
    bad = ObjectAccessIn.model_validate({"manage": {"roles": ["owner"]}})
    with pytest.raises(ObjectAccessError) as e:
        validate_record(bad, kind="agent", current=ObjectAccess(), members=set())
    assert _code(e) == "invalid_role"
    # 새로 이름 댄 사람은 멤버여야 하고, 이미 있던 사람은 나갔어도 남는다
    stranger = ObjectAccessIn.model_validate({"manage": {"people": ["gone", "new"]}})
    with pytest.raises(ObjectAccessError) as e:
        validate_record(stranger, kind="agent", current=ObjectAccess(), members=set())
    assert _code(e) == "unknown_person" and e.value.extra["people"] == ["gone", "new"]
    current = ObjectAccess.model_validate({"use": {"people": ["gone"]}})
    with pytest.raises(ObjectAccessError) as e:
        validate_record(stranger, kind="agent", current=current, members=set())
    assert e.value.extra["people"] == ["new"]
    kept = validate_record(
        ObjectAccessIn.model_validate({"manage": {"people": ["gone"]}}),
        kind="agent",
        current=current,
        members=set(),
    )
    assert kept.manage.people == ["gone"]
    # 서비스와 서비스 어카운트의 sub 는 사람이 아니라 멤버 줄에 있어도 거절한다
    robots = ObjectAccessIn.model_validate({"manage": {"people": ["svc:x", "sa:y"]}})
    with pytest.raises(ObjectAccessError) as e:
        validate_record(robots, kind="agent", current=ObjectAccess(), members={"svc:x", "sa:y"})
    assert e.value.extra["people"] == ["svc:x", "sa:y"]


def test_body_limits() -> None:
    # 요청은 모르는 칸과 주체가 50개 넘는 칸을 거절하고, 저장된 문서는 뒤 판의 칸을 버리고 읽는다
    with pytest.raises(ValueError):
        ObjectAccessIn.model_validate({"manage": {"tenants": ["b"]}})
    for key in ("roles", "groups", "people"):
        with pytest.raises(ValueError):
            ObjectAccessIn.model_validate({"manage": {key: [f"s{i}" for i in range(51)]}})
    stored = ObjectAccess.model_validate({"manage": {"people": ["a"], "later": 1}, "call": {}})
    assert stored.manage.people == ["a"]


def test_check_new_owner() -> None:
    check_new_owner("dev", {"dev": "developer"})
    check_new_owner("ta", {"ta": "tenant-admin"})
    for sub, roles in (
        ("view", {"view": "viewer"}),
        ("gone", {}),
        ("svc:x", {"svc:x": "developer"}),
    ):
        with pytest.raises(ObjectAccessError) as e:
            check_new_owner(sub, roles)
        assert _code(e) == "invalid_owner"
