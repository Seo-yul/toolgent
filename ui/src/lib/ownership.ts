/**
 * 소유자와 접근 기록의 화면 쪽 규칙 (P91 5.1~5.4·5.8절, D121). 서버가 판정을 맡고 화면은 응답의 `permissions` 로 버튼을 그리므로
 * 여기에는 모양과 이름을 다루는 순수 함수만 둔다.
 */
import type { OwnedKind } from "@/api/ownership";
import { OBJECT_ACTIONS, type MeOut, type ObjectAccess, type ObjectAction, type ObjectSubjects, type PersonRef, type TenantPerson } from "@/api/types";
import type { Messages } from "@/i18n";
import { hasScope } from "@/lib/auth";

/** 승인자의 scope. 승인자는 이 scope 와 그 Agent 의 편집 권한을 함께 가진 사람이다(`isApprover`). */
export const APPROVE_SCOPE = "agent:approve";

/** 종류마다 목록·상세 캐시 키의 첫 조각. 상세 키는 `[조각, 테넌트, id]` 다. */
export const OWNED_COLLECTION: Record<OwnedKind, string> = {
  agent: "agents",
  gateway: "gateways",
  "mcp-server": "mcp-servers",
  "backend-api": "backend-apis",
  "data-service": "data-services",
  "knowledge-base": "knowledge-bases",
};

/** 빈 목록의 최소 role. 서버의 `auth/object_access.py` `DEFAULT_MIN_ROLE` 과 같다. */
export const OBJECT_DEFAULT_ROLE: Record<ObjectAction, string> = { manage: "developer", use: "viewer" };

/** 기록을 갖는 응답이 함께 갖는 칸. 여섯 종류의 상세와 목록, owner·access 라우트의 답이 같은 이름으로 낸다. */
export interface OwnedFields {
  owner: PersonRef | null;
  access: ObjectAccess;
  people: PersonRef[];
  permissions: { manage: boolean; use: boolean; owner: boolean };
}

function copySubjects(s: Partial<ObjectSubjects> | undefined): ObjectSubjects {
  return { roles: [...(s?.roles ?? [])], groups: [...(s?.groups ?? [])], people: [...(s?.people ?? [])] };
}

/** 응답의 기록을 두 동작 × 세 목록이 모두 있는 사본으로. 편집기가 이 사본을 고친다. */
export function normalizeObjectAccess(access: Partial<ObjectAccess> | null | undefined): ObjectAccess {
  return { manage: copySubjects(access?.manage), use: copySubjects(access?.use) };
}

/** 동작의 세 목록이 모두 비었는가. 비면 그 동작은 역할 규칙을 따른다. */
export function isEmptySubjects(s: ObjectSubjects): boolean {
  return !s.roles.length && !s.groups.length && !s.people.length;
}

/** 두 기록이 같은가. 저장 단추를 바뀐 것이 있을 때만 살린다. */
export function sameObjectAccess(a: ObjectAccess, b: ObjectAccess): boolean {
  return OBJECT_ACTIONS.every((action) => (["roles", "groups", "people"] as const).every((k) => a[action][k].join("\n") === b[action][k].join("\n")));
}

/** 이름 하나. 테넌트를 나간 사람이면 그 표시를 붙인다. */
export function personName(t: Messages, person: Pick<PersonRef, "name" | "member">): string {
  return person.member ? person.name : t.detail.ownerAccessCard.left(person.name);
}

/** 소유자의 이름. 없으면 null 이다. */
export function ownerName(t: Messages, owner: PersonRef | null): string | null {
  return owner ? personName(t, owner) : null;
}

/**
 * 목록에 든 sub 의 이름. 응답이 실은 이름(`people`, 나간 사람은 member 가 거짓)을 먼저 보고, 막 고른 사람은 디렉터리에서 찾는다.
 * 둘 다 모르면 sub 그대로다.
 */
export function personLabel(t: Messages, sub: string, options: { directory: readonly TenantPerson[]; known: readonly PersonRef[] }): string {
  const known = options.known.find((p) => p.sub === sub);
  if (known) return personName(t, known);
  return options.directory.find((p) => p.sub === sub)?.name ?? sub;
}

/** 편집 목록에 없는 사람에게 버튼이 꺼진 까닭. 편집할 수 있으면 null 이다. */
export function manageLockedText(t: Messages, item: Pick<OwnedFields, "owner" | "permissions">): string | null {
  return item.permissions.manage ? null : t.detail.ownerAccessCard.manageLocked(ownerName(t, item.owner));
}

/**
 * 편집 목록에 없어 꺼지는 단추의 `disabled` 와 `title`. lockedReason 은 `manageLockedText` 의 값이고 null 이면 켜진다. busy 는 그 밖에
 * 단추를 끄는 조건이다. `<Button {...lockedButton(lockedReason)} ...>` 로 펼친다.
 */
export function lockedButton(lockedReason: string | null, busy = false): { disabled: boolean; title: string | undefined } {
  return { disabled: busy || lockedReason !== null, title: lockedReason ?? undefined };
}

/**
 * 그 Agent 의 승인자인가 (P91 5.5절). 테넌트의 `agent:approve` 와 그 Agent 의 편집 권한(`permissions.manage`)을 함께 가진 사람이다.
 * 서버의 `services/session_readers.is_approver` 와 같다. 남의 평가·대화·실행과 평가 세트를 읽고, 남의 세션에 결정한다.
 */
export function isApprover(me: MeOut | null, tenant: string, manage: boolean): boolean {
  return hasScope(me, tenant, APPROVE_SCOPE) && manage;
}
