/**
 * 테넌트의 사람 디렉터리 목 (P91 5.4절): /tenants/{tenant}/people, peopleState, 그리고 owner 라우트들이 같이 쓰는 받는 사람의 규칙.
 *
 * 다른 목 파일을 가져오지 않는 잎 모듈이다. 허브 항목(hub.ts)과 Skill(skills.ts)의 owner 핸들러, 여섯 종류의 owner·access
 * 핸들러(ownership.ts)가 여기의 `ownerRef`·`invalidOwner`·`ownerOnlyRefusal` 을 쓴다. 규칙은 플랫폼의 `auth/object_access.py` `check_new_owner` 와 같다.
 */
import type { PersonRef, TenantPerson } from "@/api/types";

import { HttpResponse, apiError, http, record } from "./core";

/** 디렉터리의 기본값. Alice 와 Carol 은 developer 이상이라 넘겨받을 수 있고, viewer 인 Bob 은 목록에만 넣을 수 있다. */
function defaultPeople(): TenantPerson[] {
  return [
    { sub: "u-alice", name: "Alice", role: "developer" },
    { sub: "u-bob", name: "Bob", role: "viewer" },
    { sub: "u-carol", name: "Carol", role: "tenant-admin" },
  ];
}

export const peopleState: { items: TenantPerson[] } = { items: defaultPeople() };

export function resetPeopleState(): void {
  peopleState.items = defaultPeople();
}

const ROLE_RANK = ["viewer", "developer", "tenant-admin", "platform-admin"];

/** sub 의 이름 칸. 디렉터리에 없으면 나간 사람처럼 sub 를 이름으로 쓴다. */
export function ownerRef(sub: string): PersonRef {
  const person = peopleState.items.find((p) => p.sub === sub);
  return { sub, name: person?.name ?? sub, member: Boolean(person) };
}

/** 받는 사람이 developer 이상인 멤버가 아니면 422 invalid_owner 다. 맞으면 null 이다. */
export function invalidOwner(sub: string): Response | null {
  const person = peopleState.items.find((p) => p.sub === sub);
  if (person && ROLE_RANK.indexOf(person.role) >= ROLE_RANK.indexOf("developer")) return null;
  return apiError(422, "invalid_owner", "the new owner must be a member of this tenant with the developer role or above", { sub });
}

/** 소유자와 테넌트 관리자만 바꾸는 라우트(owner·access)가 그 밖의 사람에게 주는 403 이다. 플랫폼의 `action: owner` 거절과 같다. */
export function ownerOnlyRefusal(): Response {
  return apiError(403, "forbidden", "only the owner and tenant-admins can change this", { action: "owner" });
}

export const peopleHandlers = [
  http.get("/tenants/:tenant/people", async ({ request }) => {
    await record(request);
    return HttpResponse.json(peopleState.items);
  }),
];
