/**
 * 여섯 종류(Agent·Gateway·MCP Server·Backend API·Database·Knowledge Base)의 소유자와 접근 기록, 테넌트의 사람 디렉터리
 * (P91 5.3·5.4절). 화면은 이 함수들만 쓰고 경로 문자열을 직접 쓰지 않는다. 허브 항목과 Skill 의 소유자는 제 모듈에 있다
 * (`resources.setHubOwner`, `skills.setSkillOwner`).
 */
import { api, unwrap } from "./client";
import type { ObjectAccessInput, Ownership, TenantPerson } from "./types";

/** 소유자와 기록을 갖는 여섯 종류. 값은 삭제 규칙(lib/deletion.ts)과 참조 카드의 리소스 이름과 같다. */
export type OwnedKind = "agent" | "gateway" | "mcp-server" | "backend-api" | "data-service" | "knowledge-base";

/**
 * 소유자를 넘긴다. 소유자(그 종류의 쓰기 scope 를 가진 동안)와 tenant-admin 만 되고(403 `forbidden`, `action: owner`), 받는 사람은
 * 그 테넌트의 developer 이상인 멤버다(422 `invalid_owner`).
 */
export async function setObjectOwner(kind: OwnedKind, id: string, sub: string): Promise<Ownership> {
  const body = { sub };
  switch (kind) {
    case "agent":
      return unwrap(await api.PUT("/agents/{agent_id}/owner", { params: { path: { agent_id: id } }, body }));
    case "gateway":
      return unwrap(await api.PUT("/gateways/{gateway_id}/owner", { params: { path: { gateway_id: id } }, body }));
    case "mcp-server":
      return unwrap(await api.PUT("/mcp-servers/{server_id}/owner", { params: { path: { server_id: id } }, body }));
    case "backend-api":
      return unwrap(await api.PUT("/backend-apis/{api_id}/owner", { params: { path: { api_id: id } }, body }));
    case "data-service":
      return unwrap(await api.PUT("/data-services/{ds_id}/owner", { params: { path: { ds_id: id } }, body }));
    case "knowledge-base":
      return unwrap(await api.PUT("/knowledge-bases/{kb_id}/owner", { params: { path: { kb_id: id } }, body }));
  }
}

/**
 * 기록 전체를 바꾼다. 권한은 소유자 넘기기와 같다. use 는 Agent 만 받고(422 `use_unsupported`), 새로 이름 댄 사람은 그 테넌트의
 * 멤버여야 하며(422 `unknown_person`, `people`), 낡은 저장은 409 다.
 */
export async function setObjectAccess(kind: OwnedKind, id: string, body: ObjectAccessInput): Promise<Ownership> {
  switch (kind) {
    case "agent":
      return unwrap(await api.PUT("/agents/{agent_id}/access", { params: { path: { agent_id: id } }, body }));
    case "gateway":
      return unwrap(await api.PUT("/gateways/{gateway_id}/access", { params: { path: { gateway_id: id } }, body }));
    case "mcp-server":
      return unwrap(await api.PUT("/mcp-servers/{server_id}/access", { params: { path: { server_id: id } }, body }));
    case "backend-api":
      return unwrap(await api.PUT("/backend-apis/{api_id}/access", { params: { path: { api_id: id } }, body }));
    case "data-service":
      return unwrap(await api.PUT("/data-services/{ds_id}/access", { params: { path: { ds_id: id } }, body }));
    case "knowledge-base":
      return unwrap(await api.PUT("/knowledge-bases/{kb_id}/access", { params: { path: { kb_id: id } }, body }));
  }
}

/** 테넌트의 멤버와 이름, 역할. 목록에 사람을 고르는 자리다. developer 이상만 읽고(people:read) viewer 는 403 이다. */
export async function listTenantPeople(tenant: string): Promise<TenantPerson[]> {
  return unwrap(await api.GET("/tenants/{tenant}/people", { params: { path: { tenant } } }));
}
