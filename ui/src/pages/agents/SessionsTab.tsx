/**
 * Agent 상세의 세션 탭 (D26·D35). 세션 색인 목록과 고른 세션의 상세다.
 *
 * 목록은 부른 사람 자신의 세션이다. 상세는 런타임의 원문 전사(`transcript.items`)를 채팅 복원과 같은 부품
 * (itemsFromTranscript·ChatItemView)으로 읽기 전용으로 그린다. 결정 콜백을 넘기지 않아 카드가 비활성이고, 보류 중이면 채팅
 * 복원처럼 살아 있는 보류로 카드를 다시 세운 뒤 결정은 승인함 탭에서 한다고 적는다.
 *
 * 피드백 탭이나 실행 기록에서 다른 사람의 대화를 열 수 있다. 대화의 내용은 대화한 사람만 읽고(P90), 다른 사람은 대화한 사람의
 * 공유나 사유를 입력한 열람이 열려 있는 동안 읽는다. 서버가 상세에 부른 사람의 자격(`access`)을 싣는다. 읽지 못하면 내용 없이
 * 턴 수, 토큰, 상태와 턴 기록만 오고, 상세는 그 까닭과 `agent:inspect` 가 있는 사람에게 사유를 입력하고 여는 단추를 세운다.
 * 공유나 열람으로 읽으면 언제까지 읽을 수 있는지 적는다. 자기 대화면 공유를 열고 끝내며 읽은 사람과 연 사람을 본다. 다시 읽은
 * 답이 내용을 주지 않으면 그 세션의 내용을 든 다른 캐시를 걷고(lib/sessionAccess.ts), 읽기가 실패하면 앞서 읽은 내용을 그리지
 * 않는다.
 *
 * 목록에는 세션 제목 칸이 있고, 런타임이 `session_admin` 을 알리면 홈 챗과 같은 제목 검색칸이 선다(P36 4절). 이름 바꾸기와
 * 삭제는 채팅의 대화 목록에서 하고, 답변 피드백의 엄지와 다시 생성 단추도 넘기지 않는다. 답의 인용 번호 칩은 채팅과
 * 같다(P36 7절). 런타임이 `citations` 를 알리면 원문 다운로드가 칩의 작은 창에 선다.
 *
 * 상세 아래에는 그 세션의 턴 기록(턴 시도마다 실행, 결과, 토큰, 비용)이 서고, 줄마다 그 턴의 트레이스 창을 연다(P37 12절).
 * 소유자가 아니고 승인 권한도 없으면 서버가 403 이라 표 자리에 그 까닭이 선다. 턴 기록은 내용이 없어 대화를 읽지 못하는 승인자도
 * 본다. 승인자는 agent:approve 와 그 Agent 의 편집 권한을 함께 가진 사람이다(P91 5.5절). agent:approve 만 있고 편집 목록에 없는
 * 사람이 다른 사람의 대화를 열어 403 을 받으면 오류 대신 그 까닭(`lockedReason`)을 적는다.
 *
 * 피드백 탭의 행은 주소의 `session`·`turn`(`sessionTurnSearch`)으로 이 탭을 연다(P36 6절). 그 세션을 먼저 고르고 상세에서
 * 그 답변의 턴 마감 줄을 강조해 보이는 자리로 내린다. 두 쿼리는 처음 한 번 읽고 주소에서 지운다.
 *
 * 턴 기록의 줄 가운데 대화한 사람이 평가 사례로 쓰는 데 동의한 평가가 있는 턴에는 "평가 사례로 복사" 가 선다(P45 8절). 동의는 피드백
 * 탭과 같은 평가 목록(첫 쪽, 피드백 탭이 더 불러온 쪽까지)에서 읽고, 승인 권한과 사례를 쓰는 권한(`agent:write`)이 함께 있어야 한다.
 *
 * 상태가 Sleeping·Waking 인 동안에는 목록과 세션 상세를 읽지 않는다(P44 8절). 목록 자리에 휴면 줄과 깨우기 단추가 서고, 상태가 그
 * 둘을 떠나면 다시 읽는다.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useRef, useState } from "react";
import { useLocation, useSearchParams } from "react-router";

import { inspectAgentSession } from "@/api/agentChat";
import { ApiError, chatBase } from "@/api/client";
import { getAgentPending, getAgentSession, listAgentSessions, listAgentTurns } from "@/api/resources";
import type { AgentPending, AgentSession, AgentSessionDetail, AgentSessionStatus, AgentTurn } from "@/api/types";
import { SleepingNotice } from "@/components/agents/AgentSleep";
import { ChatItemView, CitationScope, SessionSearch, SessionSharingLines, ShareDialog, shareOpen, useShareActions, type ChatItem } from "@/components/chat";
import { ErrorMessage } from "@/components/ErrorMessage";
import { queryGate } from "@/components/QueryGate";
import { TraceDrawer, type TraceTarget } from "@/components/trace/TraceDrawer";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Field, Select, Textarea } from "@/components/ui/input";
import { Modal } from "@/components/ui/modal";
import { EmptyRow, Table, TBody, TD, TH, THead, TR } from "@/components/ui/table";
import { useConfirmAction } from "@/components/ui/useConfirmAction";
import { useT } from "@/i18n";
import { itemsFromTranscript, reopenPending } from "@/lib/assistant";
import { runStatusName } from "@/lib/agentEvents";
import { pausesRuntimeReads } from "@/lib/agentSleep";
import { hasScope, useAuthState } from "@/lib/auth";
import { copyableRating } from "@/lib/evaluation";
import { APPROVE_SCOPE, isApprover } from "@/lib/ownership";
import { agentPendingKey, agentSessionKey, agentSessionsKey, agentTurnsKey } from "@/lib/queryKeys";
import { RUNTIME_SESSION_ADMIN, type ChatFeatures } from "@/lib/runtimeFeatures";
import { INSPECT_REASON_MAX_CHARS, forgetSessionContent, readsConversation } from "@/lib/sessionAccess";
import { useTenant } from "@/lib/tenant";
import { formatUsd, tokensOf } from "@/lib/usage";
import { cn, formatDate, formatNumber } from "@/lib/utils";

import { CopyCaseDialog } from "./EvaluationCaseEditor";
import { useAgentFeedbackList } from "./useFeedbackList";

/** 목록 칸 수다. 비었거나 불러오는 줄이 표 폭을 채운다. */
const SESSION_COLUMNS = 7;
/** 동의를 찾는 평가 목록의 거르개. 피드백 탭의 거르개 없는 목록과 같은 키다. */
const NO_FILTER = {};
/** 다른 탭이 이 탭의 한 대화와 그 답변을 여는 주소 쿼리 이름이다. */
const SESSION_PARAM = "session";
const TURN_PARAM = "turn";

/** 세션 탭을 열어 그 세션을 고르고 그 답변으로 내려가는 주소 쿼리다. */
export function sessionTurnSearch(sessionId: string, turnId: string): string {
  return new URLSearchParams({ tab: "sessions", [SESSION_PARAM]: sessionId, [TURN_PARAM]: turnId }).toString();
}

export function SessionsTab({
  agentId,
  features,
  phase = null,
  manage,
  use,
  lockedReason,
}: {
  agentId: string;
  features: ChatFeatures;
  /** 상태의 phase. Sleeping·Waking 이면 런타임을 읽지 않는다. */
  phase?: string | null;
  /** 그 Agent 의 편집 권한(permissions.manage). agent:approve 와 함께 있어야 승인자다. */
  manage: boolean;
  /** 그 Agent 와 대화할 수 있는가(permissions.use). 잠든 Agent 의 깨우기 단추를 가른다. */
  use: boolean;
  /** 편집 목록에 없는 까닭(lib/ownership.ts manageLockedText). 편집할 수 있으면 null 이다. */
  lockedReason: string | null;
}) {
  const t = useT();
  const text = t.agents.sessions;
  const tenant = useTenant();
  const { me } = useAuthState();
  // agent:approve 가 있어도 편집 목록에 없으면 승인자가 아니다. 그 사람이 받은 403 자리에 이 까닭이 선다
  const refusal = hasScope(me, tenant, APPROVE_SCOPE) ? lockedReason : null;
  const searchable = features.has(RUNTIME_SESSION_ADMIN);
  const [status, setStatus] = useState<"" | AgentSessionStatus>("");
  const [query, setQuery] = useState("");
  const linked = useLinkedTurn();
  const [selected, setSelected] = useState<string | null>(linked.session);
  const paused = pausesRuntimeReads(phase);
  // 검색어는 런타임이 session_admin 을 알렸을 때만 보낸다. 없으면 플랫폼이 409 로 막는다
  const q = searchable ? query : "";
  const list = useQuery({
    queryKey: agentSessionsKey(tenant, agentId, { status, q }),
    queryFn: () => listAgentSessions(agentId, status || undefined, q),
    enabled: !paused,
  });
  const rows = list.data ?? [];
  return (
    <div className="grid grid-cols-1 gap-4 xl:grid-cols-[1fr_28rem]">
      <Card data-testid="sessions-card">
        <CardHeader>
          <CardTitle>{t.agents.tabs.sessions}</CardTitle>
          {searchable ? <SessionSearch onSearch={setQuery} placeholder={text.search} testId="sessions-search" className="ml-auto w-44" /> : null}
          <Select aria-label={text.statusFilter} data-testid="sessions-status" className="h-8 w-36 text-xs" value={status} onChange={(e) => setStatus(e.target.value as "" | AgentSessionStatus)}>
            <option value="">{t.detail.stateCountLine.total}</option>
            <option value="active">{text.states.active}</option>
            <option value="pending">{text.states.pending}</option>
            <option value="closed">{text.states.closed}</option>
          </Select>
        </CardHeader>
        {paused ? null : <ErrorMessage error={list.error} />}
        {paused ? (
          <SleepingNotice agentId={agentId} use={use} text={t.agents.sleepingList} phase={phase} className="m-4" testId="sessions-sleeping" />
        ) : (
          <Table data-testid="sessions-table">
            <THead>
              <tr>
                <TH>{text.columns.session}</TH>
                <TH>{text.columns.title}</TH>
                <TH>{text.columns.user}</TH>
                <TH>{text.columns.status}</TH>
                <TH>{text.columns.turns}</TH>
                <TH>{text.columns.tokens}</TH>
                <TH>{text.columns.lastTurn}</TH>
              </tr>
            </THead>
            <TBody>
              {list.isLoading ? (
                <EmptyRow colSpan={SESSION_COLUMNS}>{t.common.loading}</EmptyRow>
              ) : rows.length ? (
                rows.map((s) => (
                  <TR key={s.session_id} data-testid={`session-row-${s.session_id}`} className={cn("cursor-pointer", selected === s.session_id && "bg-hover")} onClick={() => setSelected(s.session_id)}>
                    <TD className="font-mono text-xs">{s.session_id}</TD>
                    <TD className="max-w-48 truncate text-xs" title={s.title ?? undefined}>
                      {s.title || <span className="text-muted">{text.untitled}</span>}
                    </TD>
                    <TD className="text-xs">{s.user_sub}</TD>
                    <TD>
                      <span className="flex flex-wrap items-center gap-1">
                        <Badge variant={s.status === "pending" ? "warn" : s.status === "active" ? "ok" : "muted"}>{s.status}</Badge>
                        {/* 마지막으로 읽은 때의 상태다. 이 탭은 읽기 전용이라 중단은 홈 챗에서 한다 (P78 4절) */}
                        {s.running ? (
                          <Badge variant="info" data-testid={`session-running-${s.session_id}`}>
                            {t.chat.runningBadge}
                          </Badge>
                        ) : null}
                      </span>
                    </TD>
                    <TD>{s.turns}</TD>
                    <TD>{formatNumber(t, tokensOf(s.usage))}</TD>
                    <TD className="text-xs text-muted">{formatDate(t, s.last_turn_at)}</TD>
                  </TR>
                ))
              ) : (
                <EmptyRow colSpan={SESSION_COLUMNS}>{q ? text.noMatch : text.empty}</EmptyRow>
              )}
            </TBody>
          </Table>
        )}
      </Card>
      <SessionDetailCard agentId={agentId} sessionId={selected} focusTurn={selected === linked.session ? linked.turn : null} features={features} paused={paused} manage={manage} refusal={refusal} />
    </div>
  );
}

/**
 * 피드백 탭이 주소에 실어 보낸 세션과 답변을 처음 한 번 읽고 주소에서 지운다. 남겨 두면 탭을 옮겨도 주소에 따라다니다가 이 탭으로
 * 돌아올 때 그 대화를 다시 고른다. 지울 때는 탭 이동처럼(lib/tabs.ts) 화면이 들고 있는 state 를 남긴다.
 */
function useLinkedTurn(): { session: string | null; turn: string | null } {
  const [params, setParams] = useSearchParams();
  const location = useLocation();
  const [linked] = useState(() => ({ session: params.get(SESSION_PARAM), turn: params.get(TURN_PARAM) }));
  useEffect(() => {
    if (!params.has(SESSION_PARAM) && !params.has(TURN_PARAM)) return;
    const next = new URLSearchParams(params);
    next.delete(SESSION_PARAM);
    next.delete(TURN_PARAM);
    setParams(next, { replace: true, state: location.state });
  }, [params, setParams, location.state]);
  return linked;
}

/** 403 이고 그 까닭이 편집 목록이면 오류 대신 그 까닭을 적는다. 그 밖에는 null 이다. */
function lockedOut(error: unknown, refusal: string | null): string | null {
  return refusal !== null && error instanceof ApiError && error.status === 403 ? refusal : null;
}

function SessionDetailCard({
  agentId,
  sessionId,
  focusTurn,
  features,
  paused,
  manage,
  refusal,
}: {
  agentId: string;
  sessionId: string | null;
  focusTurn: string | null;
  features: ChatFeatures;
  paused: boolean;
  manage: boolean;
  refusal: string | null;
}) {
  const t = useT();
  const text = t.agents.sessions;
  const tenant = useTenant();
  const queryClient = useQueryClient();
  const detail = useQuery({
    queryKey: agentSessionKey(tenant, agentId, sessionId),
    queryFn: async () => {
      const read = await getAgentSession(chatBase(agentId), sessionId as string);
      // 공유나 열람이 끝나 내용을 읽지 못하게 됐다. 앞서 읽어 둔 내용을 걷는다
      if (!readsConversation(read.session.access)) forgetSessionContent(queryClient, tenant, agentId, sessionId as string);
      return read;
    },
    enabled: Boolean(sessionId) && !paused,
  });
  // 읽기가 실패하면 앞서 읽은 답을 그리지 않는다. 공유가 끝난 뒤의 거절에 옛 내용이 남지 않게 한다
  const read = detail.isError ? undefined : detail.data;
  const readable = read ? readsConversation(read.session.access) : false;
  // 상세의 pending 은 참·거짓뿐이라 승인 카드에 보일 요청 내용은 따로 받는다. 대화를 읽지 못하면 묻지 않는다
  const pending = useQuery({
    queryKey: agentPendingKey(tenant, agentId, sessionId),
    queryFn: () => getAgentPending(chatBase(agentId), sessionId as string),
    enabled: Boolean(sessionId) && readable && Boolean(read?.pending) && !paused,
  });
  return (
    <Card data-testid="session-detail">
      <CardHeader>
        <CardTitle>{text.detailTitle}</CardTitle>
        {sessionId ? <span className="font-mono text-xs text-muted">{sessionId}</span> : null}
      </CardHeader>
      <CardContent className="flex flex-col gap-2">
        {!sessionId ? <p className="text-sm text-muted">{text.pick}</p> : null}
        {detail.isLoading ? <p className="text-sm text-muted">{t.common.loading}</p> : null}
        {lockedOut(detail.error, refusal) ? (
          <p className="text-sm text-muted" data-testid="session-locked">
            {refusal}
          </p>
        ) : (
          <ErrorMessage error={detail.error} />
        )}
        {read && sessionId ? (
          readable ? (
            <>
              <SessionReading agentId={agentId} sessionId={sessionId} detail={read} />
              <SessionConversation agentId={agentId} detail={read} pending={pending.data} focusTurn={focusTurn} features={features} />
            </>
          ) : (
            <SessionUnreadable agentId={agentId} sessionId={sessionId} session={read.session} />
          )
        ) : null}
        {read && sessionId ? <TurnTable agentId={agentId} sessionId={sessionId} manage={manage} refusal={refusal} /> : null}
      </CardContent>
    </Card>
  );
}

/** 세션의 턴 기록. 줄마다 그 턴의 실행들을 트레이스 창으로 열고, 동의한 평가가 있는 턴은 평가 사례로 복사한다. */
function TurnTable({ agentId, sessionId, manage, refusal }: { agentId: string; sessionId: string; manage: boolean; refusal: string | null }) {
  const t = useT();
  const text = t.agents.sessions;
  const tenant = useTenant();
  const [target, setTarget] = useState<TraceTarget | null>(null);
  const copyTurns = useCopyableTurns(agentId, sessionId, manage);
  const [copying, setCopying] = useState<string | null>(null);
  const turns = useQuery({ queryKey: agentTurnsKey(tenant, agentId, sessionId), queryFn: () => listAgentTurns(agentId, sessionId) });
  // 404 는 소유자를 아직 정할 수 없는 것(첫 turn_start 가 오기 전)이라 턴이 없다고 보인다
  const missing = turns.error instanceof ApiError && turns.error.status === 404;
  const locked = lockedOut(turns.error, refusal);
  const gate = missing || locked ? null : queryGate(turns, { testId: "session-turns-error" });
  return (
    <div className="flex flex-col gap-2" data-testid="session-turns">
      <span className="text-xs font-medium text-muted">{text.turnsTitle}</span>
      {gate}
      {locked ? (
        <p className="text-xs text-muted" data-testid="session-turns-locked">
          {locked}
        </p>
      ) : null}
      {missing || (!gate && turns.data) ? (
        <Table>
          <THead>
            <tr>
              <TH>{text.turnColumns.turn}</TH>
              <TH>{text.turnColumns.runs}</TH>
              <TH>{text.turnColumns.status}</TH>
              <TH>{text.turnColumns.start}</TH>
              <TH>{text.turnColumns.tokens}</TH>
              <TH>{text.turnColumns.cost}</TH>
              <TH>
                <span className="sr-only">{text.openTrace}</span>
              </TH>
              {copyTurns ? (
                <TH>
                  <span className="sr-only">{t.agents.evaluation.copy.action}</span>
                </TH>
              ) : null}
            </tr>
          </THead>
          <TBody>
            {turns.data?.length ? (
              turns.data.map((turn) => (
                <TurnRow
                  key={turn.turn_id}
                  turn={turn}
                  onOpen={() => setTarget({ sessionId, turnId: turn.turn_id })}
                  copy={copyTurns ? (copyTurns.has(turn.turn_id) ? () => setCopying(turn.turn_id) : null) : undefined}
                />
              ))
            ) : (
              <EmptyRow colSpan={copyTurns ? 8 : 7}>{text.noTurns}</EmptyRow>
            )}
          </TBody>
        </Table>
      ) : null}
      <TraceDrawer agentId={agentId} target={target} onClose={() => setTarget(null)} />
      {copying ? <CopyCaseDialog agentId={agentId} sessionId={sessionId} turnId={copying} onClose={() => setCopying(null)} /> : null}
    </div>
  );
}

/**
 * 그 세션에서 평가 사례로 복사할 수 있는 턴의 id. 승인자(agent:approve 와 그 Agent 의 편집 권한 manage)가 아니거나 사례를 쓰는
 * 권한이 없으면 null 이고 칸이 서지 않는다. 피드백 탭과 같은 키의 목록이라 그 탭이 불러온 쪽도 함께 읽는다.
 */
function useCopyableTurns(agentId: string, sessionId: string, manage: boolean): ReadonlySet<string> | null {
  const tenant = useTenant();
  const { me } = useAuthState();
  const allowed = isApprover(me, tenant, manage) && hasScope(me, tenant, "agent:write");
  const list = useAgentFeedbackList(agentId, NO_FILTER, { enabled: allowed });
  return useMemo(() => {
    if (!allowed) return null;
    const rows = list.data?.pages.flatMap((p) => p.items) ?? [];
    return new Set(rows.filter((f) => f.session_id === sessionId && copyableRating(f)).map((f) => f.turn_id));
  }, [allowed, list.data, sessionId]);
}

/** copy 는 칸이 있으면 그 턴의 복사(동의한 평가가 없으면 null), 칸이 없으면 undefined 다. */
function TurnRow({ turn, onOpen, copy }: { turn: AgentTurn; onOpen: () => void; copy?: (() => void) | null }) {
  const t = useT();
  const text = t.agents.sessions;
  const last = turn.runs.at(-1);
  return (
    <TR data-testid={`session-turn-${turn.turn_id}`}>
      <TD>
        {turn.turn ?? "-"}
        {turn.regenerated ? (
          <Badge variant="muted" className="ml-1.5">
            {text.regenerated}
          </Badge>
        ) : null}
      </TD>
      <TD>{turn.runs.length}</TD>
      <TD>{runStatusName(t, last?.status)}</TD>
      <TD className="text-xs text-muted">{formatDate(t, turn.runs[0]?.start)}</TD>
      <TD>{formatNumber(t, tokensOf(turn.usage))}</TD>
      <TD>{turn.cost_usd == null ? "-" : formatUsd(t, turn.cost_usd)}</TD>
      <TD>
        <Button size="sm" variant="ghost" data-testid={`session-turn-${turn.turn_id}-trace`} onClick={onOpen}>
          {text.openTrace}
        </Button>
      </TD>
      {copy !== undefined ? (
        <TD>
          {copy ? (
            <Button size="sm" variant="outline" data-testid={`session-turn-${turn.turn_id}-copy`} onClick={copy}>
              {t.agents.evaluation.copy.action}
            </Button>
          ) : null}
        </TD>
      ) : null}
    </TR>
  );
}

function SessionConversation({
  agentId,
  detail,
  pending,
  focusTurn,
  features,
}: {
  agentId: string;
  detail: AgentSessionDetail;
  pending: AgentPending | undefined;
  focusTurn: string | null;
  features: ChatFeatures;
}) {
  const t = useT();
  const text = t.agents.sessions;
  const { session } = detail;
  // 번호 표가 출처를 든 카드 객체로 다시 만들지를 정하므로 상세가 그대로면 같은 항목을 쓴다
  const items = useMemo(() => sessionItems(detail, pending), [detail, pending]);
  const chat = useMemo(() => chatBase(agentId), [agentId]);
  const focusAt = focusTurn ? items.findIndex((it) => it.kind === "done" && it.turn_id === focusTurn) : -1;
  const focusRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    // jsdom 에는 scrollIntoView 가 없다
    focusRef.current?.scrollIntoView?.({ block: "center" });
  }, [focusAt]);
  return (
    <>
      <SessionBadges session={session} />
      <div className="flex flex-col gap-2" data-testid="session-messages">
        <CitationScope items={items} chat={chat} sessionId={session.session_id} features={features}>
          {items.length ? (
            items.map((it, i) =>
              i === focusAt ? (
                <div key={i} ref={focusRef} className="rounded-chip border border-accent-line bg-accent-soft px-1" data-testid="session-focused-turn">
                  <ChatItemView index={i} item={it} />
                </div>
              ) : (
                <ChatItemView key={i} index={i} item={it} />
              ),
            )
          ) : (
            <p className="text-sm text-muted">{text.noMessages}</p>
          )}
        </CitationScope>
      </div>
      {detail.pending ? (
        <p className="text-xs text-muted" data-testid="session-pending-note">
          {text.decideInInbox}
        </p>
      ) : null}
    </>
  );
}

/** 세션 상세 머리의 배지다. 턴 수, 토큰, 상태는 내용이 아니라 대화를 읽지 못해도 보인다. */
function SessionBadges({ session }: { session: AgentSession }) {
  const t = useT();
  const text = t.agents.sessions;
  return (
    <div className="flex flex-wrap gap-2 text-xs text-muted" data-testid="session-badges">
      <Badge variant="muted">{text.turns(session.turns)}</Badge>
      <Badge variant="muted">{text.input(session.usage.input_tokens)}</Badge>
      <Badge variant="muted">{text.output(session.usage.output_tokens)}</Badge>
      <Badge variant={session.status === "pending" ? "warn" : "muted"}>{session.status}</Badge>
    </div>
  );
}

/**
 * 읽는 대화의 머리 줄. 자기 대화면 공유를 열고 끝내며 읽은 사람과 연 사람을 보고, 공유나 열람으로 읽으면 언제까지 읽을 수 있는지
 * 적는다.
 */
function SessionReading({ agentId, sessionId, detail }: { agentId: string; sessionId: string; detail: AgentSessionDetail }) {
  const t = useT();
  const text = t.agents.sessions;
  const actions = useShareActions(agentId);
  const share = useConfirmAction(async (sid: string) => actions?.share(sid));
  const { access, access_until: until } = detail.session;
  if (access === "shared" || access === "inspect") {
    return (
      <p className="text-xs text-muted" data-testid="session-readable">
        {access === "shared" ? text.readableShared(formatDate(t, until)) : text.readableInspect(formatDate(t, until))}
      </p>
    );
  }
  if (access !== "own") return null;
  const sharing = { share: detail.share ?? null, inspections: detail.inspections ?? [] };
  return (
    <div className="flex flex-col gap-1">
      {!shareOpen(sharing) ? (
        <div>
          <Button size="sm" variant="outline" data-testid="session-share" onClick={() => share.ask(sessionId)}>
            {t.chat.sharing.share}
          </Button>
        </div>
      ) : null}
      <SessionSharingLines sharing={sharing} onStop={actions ? () => actions.stop(sessionId) : undefined} />
      <ShareDialog dialog={share.dialog} error={share.error} />
    </div>
  );
}

/** 읽지 못하는 대화. 내용 없이 배지와 그 까닭이 서고, `agent:inspect` 가 있으면 사유를 입력하고 연다. */
function SessionUnreadable({ agentId, sessionId, session }: { agentId: string; sessionId: string; session: AgentSession }) {
  const t = useT();
  const text = t.agents.sessions;
  const tenant = useTenant();
  const { me } = useAuthState();
  const [inspecting, setInspecting] = useState(false);
  return (
    <>
      <SessionBadges session={session} />
      <p className="text-sm text-muted" data-testid="session-not-readable">
        {text.notReadable}
      </p>
      {hasScope(me, tenant, "agent:inspect") ? (
        <div>
          <Button size="sm" variant="outline" data-testid="session-inspect" onClick={() => setInspecting(true)}>
            {text.inspect.action}
          </Button>
        </div>
      ) : null}
      {inspecting ? <InspectDialog agentId={agentId} sessionId={sessionId} onClose={() => setInspecting(false)} /> : null}
    </>
  );
}

/** 사유를 입력하고 남의 대화를 1시간 동안 여는 창이다. 열리면 상세를 다시 읽어 내용을 그린다. */
function InspectDialog({ agentId, sessionId, onClose }: { agentId: string; sessionId: string; onClose: () => void }) {
  const t = useT();
  const text = t.agents.sessions.inspect;
  const tenant = useTenant();
  const queryClient = useQueryClient();
  const [reason, setReason] = useState("");
  const open = useMutation({
    mutationFn: () => inspectAgentSession(agentId, sessionId, reason.trim()),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: agentSessionKey(tenant, agentId, sessionId) });
      onClose();
    },
  });
  return (
    <Modal open title={text.action} testId="inspect-dialog" closeTestId="inspect-dialog-close" onClose={() => (open.isPending ? undefined : onClose())}>
      <form
        className="flex flex-col gap-3 px-5 py-4"
        onSubmit={(e) => {
          e.preventDefault();
          open.mutate();
        }}
      >
        <Field label={text.reason} htmlFor="inspect-reason" hint={text.hint}>
          <Textarea id="inspect-reason" data-testid="inspect-reason" className="font-sans text-sm" maxLength={INSPECT_REASON_MAX_CHARS} value={reason} onChange={(e) => setReason(e.target.value)} />
        </Field>
        <ErrorMessage error={open.error} testId="inspect-error" />
        <div className="flex justify-end gap-2">
          <Button variant="ghost" disabled={open.isPending} onClick={onClose}>
            {t.common.cancel}
          </Button>
          <Button type="submit" data-testid="inspect-submit" disabled={open.isPending || !reason.trim()}>
            {open.isPending ? text.opening : text.submit}
          </Button>
        </div>
      </form>
    </Modal>
  );
}

/**
 * 세션 상세를 채팅 항목으로 옮긴다. 전사를 채팅 복원과 같은 규칙으로 되살리고, 보류 중이면 살아 있는 보류로 마지막 승인
 * 카드를 다시 세운다(ChatPanel 의 복원과 같다).
 */
function sessionItems(detail: AgentSessionDetail, pending: AgentPending | undefined): ChatItem[] {
  const items = itemsFromTranscript(detail.transcript?.items);
  return detail.pending && pending ? reopenPending(items, pending) : items;
}
