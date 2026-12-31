"""테넌트의 사람과 그 이름 (P91 5.1절, 5.4절).

멤버는 그 테넌트의 소속 줄이다(manual 과 okta_group). platform-admin 의 `*` 줄은 멤버가 아니다.
이름은 local 모드에서 사용자의 표시 이름(없으면 사용자 이름), oidc 모드에서 사람 기록의 이름이고,
찾지 못하면 sub 다. 이름은 저장하지 않고 응답할 때마다 찾는다. 소유자 줄과 목록의 사람, 사람
고르기 목록(`GET /api/tenants/{tenant}/people`)이 이것을 쓴다.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from toolgent.auth import rbac
from toolgent.store.idp_people import MongoIdpPeopleStore
from toolgent.store.memberships import MongoMembershipStore
from toolgent.store.users import MongoUserStore


class PeopleDirectory:
    def __init__(
        self,
        memberships: MongoMembershipStore,
        users: MongoUserStore,
        idp_people: MongoIdpPeopleStore,
        auth_mode: str,
    ):
        self.memberships = memberships
        self.users = users
        self.idp_people = idp_people
        self.auth_mode = auth_mode
        # 요청 하나의 사본(`per_request`)만 테넌트의 소속 줄을 들고 있는다
        self._roles: dict[str, dict[str, str]] | None = None

    def per_request(self) -> PeopleDirectory:
        """요청 하나가 쓰는 사본. 테넌트의 소속 줄을 한 번만 읽어, 저장의 검사와 응답의 소유자 줄이
        같은 줄을 본다."""
        copy = PeopleDirectory(self.memberships, self.users, self.idp_people, self.auth_mode)
        copy._roles = {}
        return copy

    async def roles(self, tenant: str) -> dict[str, str]:
        """tenant 의 멤버와 그 role. 소속 줄이 둘이면 높은 role 이다."""
        if self._roles is not None and tenant in self._roles:
            return self._roles[tenant]
        out: dict[str, str] = {}
        for m in await self.memberships.list_for_tenant(tenant):
            out[m.sub] = rbac.merge_role(m.role, out.get(m.sub))
        if self._roles is not None:
            self._roles[tenant] = out
        return out

    async def names(self, subs: Iterable[str]) -> dict[str, str]:
        """sub → 화면에 쓸 이름. 찾지 못한 사람은 sub 그대로다."""
        wanted = {s for s in subs if s}
        found: dict[str, str | None] = {}
        if wanted and self.auth_mode == "local":
            for sub, user in (await self.users.get_many(wanted)).items():
                found[sub] = user.display_name or user.username
        elif wanted and self.auth_mode == "oidc":
            for sub, person in (await self.idp_people.get_many(wanted)).items():
                found[sub] = person.username or person.email
        return {s: found.get(s) or s for s in wanted}

    async def members(self, tenant: str) -> list[dict[str, Any]]:
        """사람 고르기 목록 `{sub, name, role}`. 이름순이다."""
        roles = await self.roles(tenant)
        names = await self.names(roles)
        rows = [{"sub": s, "name": names[s], "role": r} for s, r in roles.items()]
        return sorted(rows, key=lambda r: (r["name"].lower(), r["sub"]))

    async def refs(self, tenant: str, subs: Iterable[str]) -> dict[str, dict[str, Any]]:
        """응답의 사람 `{sub, name, member}`. member 는 지금 tenant 의 멤버인가다. 나간 사람도
        목록과 소유자에 남고 화면이 그렇게 적는다 (5.3절)."""
        wanted = [s for s in dict.fromkeys(subs) if s]
        if not wanted:
            return {}
        roles = await self.roles(tenant)
        names = await self.names(wanted)
        return {s: {"sub": s, "name": names[s], "member": s in roles} for s in wanted}
