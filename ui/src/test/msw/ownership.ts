/**
 * 여섯 종류의 소유자와 접근 기록 목 (P91 5.3절): /{종류}/{id}/owner 와 /{종류}/{id}/access.
 *
 * 두 라우트는 플랫폼처럼 `OwnershipOut` 을 답하고, 상태를 가진 종류(Agent·Gateway·MCP Server·Knowledge Base)는 그 문서의 owner·
 * access·people 도 바꾼다. 화면이 답을 상세 캐시에 넣은 뒤 목록을 무효화해 다시 읽어도 같은 값이 온다. 넘기기의 답은 지금 기록을, 기록
 * 저장의 답은 지금 소유자를 그대로 싣는다(고정 픽스처뿐인 Backend API·Database 는 빈 기록과 null 이고 상태도 없다). 받는 사람의 규칙(people.ts `invalidOwner`), 목록의 사람(멤버, 422 unknown_person),
 * Agent 밖의 use(422 use_unsupported)는 플랫폼의 `auth/object_access.py` 와 같다.
 */
import type { ObjectAccess, ObjectAccessInput, Ownership, PersonRef } from "@/api/types";

import { agentState } from "./agents";
import { HttpResponse, apiError, http, record } from "./core";
import { gatewayState } from "./gateways";
import { knowledgeState } from "./knowledge";
import { mcpServerState } from "./mcp-servers";
import { invalidOwner, ownerRef, peopleState } from "./people";

/** 여섯 종류의 경로 조각. 플랫폼 라우터의 접두사와 같다. */
const COLLECTIONS = ["agents", "gateways", "mcp-servers", "backend-apis", "data-services", "knowledge-bases"] as const;
type Collection = (typeof COLLECTIONS)[number];

function subjects(s: ObjectAccessInput["manage"]) {
  return { roles: [...(s?.roles ?? [])], groups: [...(s?.groups ?? [])], people: [...(s?.people ?? [])] };
}

type Owned = { id: string; owner: PersonRef | null; access: ObjectAccess; people: PersonRef[] };

/** 종류의 상태 배열. 상태가 없는 종류는 빈 배열이다. reset 이 매번 새 배열을 만들므로 칸을 바꿔 넣어도 픽스처 상수는 그대로다. */
function itemsOf(collection: Collection): Owned[] {
  if (collection === "agents") return agentState.items;
  if (collection === "gateways") return gatewayState.items;
  if (collection === "mcp-servers") return mcpServerState.items;
  if (collection === "knowledge-bases") return knowledgeState.items;
  return [];
}

/** 지금 문서의 소유자와 기록. 상태가 없는 종류와 없는 id 는 null 이다. */
function current(collection: Collection, id: string): Owned | null {
  return itemsOf(collection).find((item) => item.id === id) ?? null;
}

/** 답을 문서에 적는다. 상태가 없는 종류와 없는 id 는 그대로 둔다. */
function store(collection: Collection, answer: Ownership): Ownership {
  const items = itemsOf(collection);
  const i = items.findIndex((item) => item.id === answer.id);
  if (i >= 0) items[i] = { ...items[i], owner: answer.owner, access: answer.access, people: answer.people };
  return answer;
}

/** 답. 부른 사람은 그대로 모든 동작을 한다(header 모드의 플랫폼 관리자). */
function ownership(id: string, owner: PersonRef | null, body: ObjectAccessInput): Ownership {
  const access = { manage: subjects(body.manage), use: subjects(body.use) };
  const people = [...new Set([...access.manage.people, ...access.use.people])].map(ownerRef);
  return { id, owner, access, people, permissions: { manage: true, use: true, owner: true } };
}

export const ownershipHandlers = COLLECTIONS.flatMap((collection) => [
  http.put(`/${collection}/:id/owner`, async ({ request, params }) => {
    const r = await record(request);
    const { sub } = r.body as { sub: string };
    const refused = invalidOwner(sub);
    if (refused) return refused;
    return HttpResponse.json(store(collection, ownership(String(params.id), ownerRef(sub), current(collection, String(params.id))?.access ?? {})));
  }),
  http.put(`/${collection}/:id/access`, async ({ request, params }) => {
    const r = await record(request);
    const body = r.body as ObjectAccessInput;
    const use = subjects(body.use);
    if (collection !== "agents" && (use.roles.length || use.groups.length || use.people.length)) {
      return apiError(422, "use_unsupported", "this resource does not take a use list yet", { kind: collection });
    }
    const unknown = [...subjects(body.manage).people, ...use.people].filter((sub) => !peopleState.items.some((p) => p.sub === sub));
    if (unknown.length) return apiError(422, "unknown_person", "some people are not members of this tenant", { people: unknown });
    return HttpResponse.json(store(collection, ownership(String(params.id), current(collection, String(params.id))?.owner ?? null, body)));
  }),
]);
