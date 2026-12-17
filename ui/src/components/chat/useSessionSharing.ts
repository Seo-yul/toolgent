/**
 * 대화한 사람이 연 공유와 그 대화를 연 열람 기록 (P90). 대화한 사람은 대화 하나를 Agent 를 만드는 개발자들에게 7일 동안 공유하고
 * 언제든지 끝낸다. 열려 있는 동안 승인 권한이 있는 사람이 그 대화를 읽고, 읽은 사람이 공유에 남는다. 사유를 입력하고 연 열람은
 * 연 사람과 때, 사유가 남는다.
 *
 * 값은 세션 상세의 `share`·`inspections` 이고 대화한 사람에게만 온다. 채팅은 대화를 되살릴 때 읽은 상세로 이 캐시를 채우고
 * (`rememberSharing`), 공유를 열고 끝내는 일(`openShare`·`endShare`)이 서버의 답으로 고친다. 그래서 이 캐시를 읽는 채팅 줄과
 * 세션 메뉴는 따로 서버를 부르지 않는다. 세션 탭의 상세는 같은 일 뒤에 다시 읽는다.
 */
import { useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";
import { useCallback, useMemo } from "react";

import { endAgentSessionShare, shareAgentSession } from "@/api/agentChat";
import type { AgentSessionDetail, AgentSessionInspection, AgentSessionShare } from "@/api/types";
import { agentSessionKey, sessionSharingKey } from "@/lib/queryKeys";
import { useTenant } from "@/lib/tenant";

export interface SessionSharing {
  /** 열린 공유. 없거나 끝났으면 null 이다. */
  share: AgentSessionShare | null;
  inspections: AgentSessionInspection[];
}

/** 공유가 지금 열려 있는가. 서버는 끝난 공유를 싣지 않지만 화면이 오래 열려 있으면 끝을 지날 수 있다. */
export function shareOpen(sharing: SessionSharing | undefined, now: number = Date.now()): boolean {
  const share = sharing?.share;
  return Boolean(share && new Date(share.expires_at).getTime() > now);
}

/** 읽은 세션 상세가 대화한 사람의 것이면 그 공유와 열람 기록을 캐시에 적는다. 남의 상세에는 두 칸이 비어 있어 적지 않는다. */
export function rememberSharing(queryClient: QueryClient, tenant: string, agentId: string, sessionId: string, detail: AgentSessionDetail): void {
  if (detail.session.access !== "own") return;
  queryClient.setQueryData<SessionSharing>(sessionSharingKey(tenant, agentId, sessionId), { share: detail.share ?? null, inspections: detail.inspections ?? [] });
}

function setShare(queryClient: QueryClient, tenant: string, agentId: string, sessionId: string, share: AgentSessionShare | null): void {
  queryClient.setQueryData<SessionSharing>(sessionSharingKey(tenant, agentId, sessionId), (prev) => ({ share, inspections: prev?.inspections ?? [] }));
  void queryClient.invalidateQueries({ queryKey: agentSessionKey(tenant, agentId, sessionId) });
}

/** 공유를 열거나 끝을 7일 뒤로 늦추고 캐시를 고친다. */
export async function openShare(queryClient: QueryClient, tenant: string, agentId: string, sessionId: string): Promise<void> {
  setShare(queryClient, tenant, agentId, sessionId, await shareAgentSession(agentId, sessionId));
}

/** 공유를 끝내고 캐시를 고친다. */
export async function endShare(queryClient: QueryClient, tenant: string, agentId: string, sessionId: string): Promise<void> {
  await endAgentSessionShare(agentId, sessionId);
  setShare(queryClient, tenant, agentId, sessionId, null);
}

/** 채팅이 읽은 세션 상세로 공유 캐시를 채우는 함수다. Agent 가 없으면(미리 보기) 아무것도 하지 않는다. */
export function useRememberSharing(agentId: string | null): (sessionId: string, detail: AgentSessionDetail) => void {
  const tenant = useTenant();
  const queryClient = useQueryClient();
  return useCallback(
    (sessionId: string, detail: AgentSessionDetail) => {
      if (agentId) rememberSharing(queryClient, tenant, agentId, sessionId, detail);
    },
    [agentId, queryClient, tenant],
  );
}

/** 그 대화의 공유와 열람 기록이다. 서버를 부르지 않고 캐시만 읽는다. 아직 모르면 undefined 다. */
export function useSessionSharing(agentId: string | null, sessionId: string | null): SessionSharing | undefined {
  const tenant = useTenant();
  const q = useQuery<SessionSharing>({ queryKey: sessionSharingKey(tenant, agentId ?? "", sessionId), queryFn: () => Promise.reject(new Error("sharing is filled from the session detail")), enabled: false });
  return q.data;
}

/** 대화 하나의 공유를 열고 끝내는 일이다. Agent 가 없으면(어시스턴트, 미리 보기) undefined 다. */
export function useShareActions(agentId: string | null): { share: (sessionId: string) => Promise<void>; stop: (sessionId: string) => Promise<void> } | undefined {
  const tenant = useTenant();
  const queryClient = useQueryClient();
  return useMemo(
    () =>
      agentId
        ? {
            share: (sessionId: string) => openShare(queryClient, tenant, agentId, sessionId),
            stop: (sessionId: string) => endShare(queryClient, tenant, agentId, sessionId),
          }
        : undefined,
    [agentId, queryClient, tenant],
  );
}
