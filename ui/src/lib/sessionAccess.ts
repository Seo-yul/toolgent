/**
 * 세션의 내용을 누가 읽는가 (P90). 내용(입력한 글과 첨부, 답, Tool 인자와 결과, 제목, 세션 파일, 트레이스 본문)은 대화한 사람이
 * 읽고, 다른 사람은 대화한 사람의 공유나 사유를 입력한 열람이 열려 있는 동안만 읽는다. 서버가 세션 줄마다 부른 사람의 자격
 * (`access`)을 싣고, 화면은 그 값으로 무엇을 그릴지 가른다.
 *
 * 공유나 열람이 끝나 다시 읽은 답이 내용을 주지 않으면, 그 세션의 내용을 든 다른 캐시(그 세션의 보류 요청과 세션 파일, 그리고
 * 이 Agent 의 트레이스 전부)도 걷는다. 트레이스 키는 세션을 담지 않아 그 세션의 것만 골라 걷을 수 없다. 다시 열린 화면이 앞서
 * 읽어 둔 내용을 먼저 그리지 않게 하려는 것이다.
 */
import type { QueryClient } from "@tanstack/react-query";

import { chatBase } from "@/api/client";
import type { SessionAccess } from "@/api/types";
import { agentPendingKey, agentTracesKey, sessionFilesKey } from "@/lib/queryKeys";

/** 사유를 입력하는 열람의 사유 길이 상한이다. 서버(`AgentSessionInspectBody`)와 같다. */
export const INSPECT_REASON_MAX_CHARS = 500;

/**
 * 그 자격으로 대화의 내용을 읽는가. 자격을 싣지 않는 옛 플랫폼은 읽을 수 있는 사람에게만 내용을 주었으므로 읽는 것으로 본다.
 */
export function readsConversation(access: SessionAccess | null | undefined): boolean {
  return access !== "none";
}

/**
 * 내용을 읽지 못하게 된 세션의 내용을 든 캐시를 걷는다. 보류 요청과 세션 파일은 그 세션의 것이고, 트레이스는 이 Agent 의 것을
 * 모두 걷는다(다음에 열 때 다시 읽는다). 세션 상세 자신은 다시 읽은 답이 덮는다.
 */
export function forgetSessionContent(queryClient: QueryClient, tenant: string, agentId: string, sessionId: string): void {
  queryClient.removeQueries({ queryKey: agentPendingKey(tenant, agentId, sessionId) });
  queryClient.removeQueries({ queryKey: sessionFilesKey(tenant, chatBase(agentId), sessionId) });
  queryClient.removeQueries({ queryKey: agentTracesKey(tenant, agentId) });
}
